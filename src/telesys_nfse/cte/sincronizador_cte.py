"""Motor de sincronização por NSU para CT-e (NT 2015.002 v1.05) com trava persistida de 1 hora."""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from telesys_nfse.banco.repositorios.cte_repo import (
    DocumentoCTePronto,
    finalizar_log_sync_cte,
    gravar_lote_cte_atomico,
    iniciar_log_sync_cte,
    obter_cursor_cte,
    registrar_bloqueio_consumo_cte,
)
from telesys_nfse.cte.cliente_dist import (
    ClienteCTeDist,
    ErroCTeDist,
    descrever_cstat_cte,
)

# Margem conservadora sobre a espera mínima de 1 hora da NT 2015.002 item 2.5
MINUTOS_ESPERA_CONSUMO_INDEVIDO_CTE = 65
PAUSA_ENTRE_LOTES_SEGUNDOS = 0.6


@dataclass
class EstadoSyncCTe:
    em_execucao: bool = False
    interrupcao_solicitada: bool = False
    ambiente: str = "homologacao"
    cnpj_atual: str = ""
    nsu_atual: int = 0
    max_nsu: int = 0
    lotes_processados: int = 0
    documentos_baixados: int = 0
    ultimo_cstat: str = ""
    proxima_consulta_em: str | None = None
    status: str = "OCIOSO"  # OCIOSO | EXECUTANDO | CONCLUIDO | INTERROMPIDO | BLOQUEADO_CONSUMO | ERRO
    mensagem: str = ""

    def para_dict(self) -> dict:
        return asdict(self)


def sincronizar_empresa_cte(
    *,
    cliente: ClienteCTeDist,
    ambiente: str,
    uf_autor: str,
    cnpj_consulta: str,
    caminho_banco: Path | None = None,
    evento_parar: threading.Event | None = None,
    ao_progredir: Callable[[dict], None] | None = None,
    pausa_entre_lotes: float = PAUSA_ENTRE_LOTES_SEGUNDOS,
    agora_fn: Callable[[], datetime] | None = None,
    max_lotes: int = 200,
) -> dict:
    """Sincroniza todos os lotes disponíveis de CT-e para um CNPJ respeitando a trava de 1 hora."""
    obter_agora = agora_fn or (lambda: datetime.now(timezone.utc))
    agora_inicio = obter_agora()
    cursor = obter_cursor_cte(ambiente, cnpj_consulta, caminho_banco, agora_utc=agora_inicio)

    if cursor["bloqueado_consumo_indevido"]:
        prox = cursor["proxima_consulta_em"]
        msg = (
            f"Consulta CT-e bloqueada para evitar Consumo Indevido (NT 2015.002). "
            f"Próxima consulta liberada em {prox}."
        )
        return {
            "status": "BLOQUEADO_CONSUMO",
            "nsu_inicial": cursor["ultimo_nsu"],
            "nsu_final": cursor["ultimo_nsu"],
            "max_nsu": cursor["max_nsu"],
            "documentos_baixados": 0,
            "notas_inseridas": 0,
            "eventos_processados": 0,
            "ultimo_cstat": cursor.get("ultimo_cstat") or "656",
            "proxima_consulta_em": prox,
            "mensagem": msg,
        }

    nsu_atual = int(cursor["ultimo_nsu"])
    max_nsu = int(cursor["max_nsu"])
    log_id = iniciar_log_sync_cte(
        ambiente=ambiente,
        cnpj_consulta=cnpj_consulta,
        nsu_inicial=nsu_atual,
        caminho_banco=caminho_banco,
    )

    total_docs = 0
    total_notas = 0
    total_eventos = 0
    lotes = 0
    ultimo_cstat = ""
    proxima_consulta: str | None = None
    status_final = "CONCLUIDO"
    mensagem_final = ""

    try:
        while lotes < max_lotes:
            if evento_parar and evento_parar.is_set():
                status_final = "INTERROMPIDO"
                mensagem_final = f"Sincronização CT-e interrompida no NSU {nsu_atual}."
                break

            resp = cliente.consultar_dist_nsu(
                uf_autor=uf_autor,
                cnpj_ou_cpf=cnpj_consulta,
                ult_nsu=nsu_atual,
            )
            lotes += 1
            ultimo_cstat = resp.cstat
            if resp.max_nsu > max_nsu:
                max_nsu = resp.max_nsu

            if resp.cstat == "137":
                prox_dt = obter_agora() + timedelta(minutes=MINUTOS_ESPERA_CONSUMO_INDEVIDO_CTE)
                proxima_consulta = prox_dt.isoformat()
                registrar_bloqueio_consumo_cte(
                    ambiente=ambiente,
                    cnpj_consulta=cnpj_consulta,
                    proxima_consulta_em=proxima_consulta,
                    cstat="137",
                    max_nsu=max_nsu,
                    caminho_banco=caminho_banco,
                )
                status_final = "CONCLUIDO"
                mensagem_final = (
                    f"Nenhum novo CT-e localizado (cStat 137). Total nesta execução: {total_docs} documento(s)."
                )
                break

            if resp.cstat == "656":
                prox_dt = obter_agora() + timedelta(minutes=MINUTOS_ESPERA_CONSUMO_INDEVIDO_CTE)
                proxima_consulta = prox_dt.isoformat()
                nsu_alinhado = resp.ult_nsu if resp.ult_nsu > nsu_atual else None
                registrar_bloqueio_consumo_cte(
                    ambiente=ambiente,
                    cnpj_consulta=cnpj_consulta,
                    proxima_consulta_em=proxima_consulta,
                    cstat="656",
                    ult_nsu_alinhado=nsu_alinhado,
                    max_nsu=max_nsu,
                    caminho_banco=caminho_banco,
                )
                if nsu_alinhado:
                    nsu_atual = nsu_alinhado
                status_final = "BLOQUEADO_CONSUMO"
                mensagem_final = descrever_cstat_cte("656", resp.xmotivo)
                break

            if resp.cstat != "138":
                status_final = "ERRO"
                mensagem_final = descrever_cstat_cte(resp.cstat, resp.xmotivo)
                break

            docs_prontos = [
                DocumentoCTePronto(
                    nsu=d.nsu,
                    schema_xml=d.schema_xml,
                    conteudo_tipo=d.conteudo_tipo,
                    xml_original=d.xml_original,
                )
                for d in resp.documentos
            ]
            maior_nsu_lote = max([d.nsu for d in docs_prontos] + [resp.ult_nsu, nsu_atual])
            chegou_ao_fim = (resp.max_nsu > 0 and maior_nsu_lote >= resp.max_nsu) or (maior_nsu_lote <= nsu_atual)

            if chegou_ao_fim:
                prox_dt = obter_agora() + timedelta(minutes=MINUTOS_ESPERA_CONSUMO_INDEVIDO_CTE)
                proxima_consulta = prox_dt.isoformat()

            res_grav = gravar_lote_cte_atomico(
                ambiente=ambiente,
                cnpj_consulta=cnpj_consulta,
                documentos=docs_prontos,
                novo_ult_nsu=maior_nsu_lote,
                novo_max_nsu=max(max_nsu, resp.max_nsu, maior_nsu_lote),
                cstat="138",
                proxima_consulta_em=proxima_consulta,
                agora_iso=obter_agora().isoformat(),
                caminho_banco=caminho_banco,
            )

            nsu_atual = maior_nsu_lote
            total_docs += res_grav["documentos_inseridos"]
            total_notas += res_grav["notas_processadas"]
            total_eventos += res_grav["eventos_processados"]

            if ao_progredir:
                ao_progredir(
                    {
                        "nsu_atual": nsu_atual,
                        "max_nsu": max_nsu,
                        "lotes_processados": lotes,
                        "documentos_baixados": total_docs,
                        "ultimo_cstat": ultimo_cstat,
                    }
                )

            if chegou_ao_fim:
                status_final = "CONCLUIDO"
                mensagem_final = (
                    f"Sincronização CT-e concluída até o NSU {nsu_atual} ({total_docs} documento(s) novo(s))."
                )
                break

            if pausa_entre_lotes > 0:
                time.sleep(pausa_entre_lotes)
        else:
            status_final = "CONCLUIDO"
            mensagem_final = f"Limite de {max_lotes} lotes atingido no NSU {nsu_atual}."

    except ErroCTeDist as exc:
        status_final = "ERRO"
        mensagem_final = str(exc)
    except Exception as exc:
        status_final = "ERRO"
        mensagem_final = f"Erro inesperado na sincronização CT-e: {exc}"

    finalizar_log_sync_cte(
        log_id=log_id,
        nsu_final=nsu_atual,
        documentos_baixados=total_docs,
        notas_inseridas=total_notas,
        eventos_processados=total_eventos,
        status=status_final,
        ultimo_cstat=ultimo_cstat,
        proxima_consulta_em=proxima_consulta,
        mensagem=mensagem_final,
        caminho_banco=caminho_banco,
    )

    return {
        "status": status_final,
        "nsu_inicial": int(cursor["ultimo_nsu"]),
        "nsu_final": nsu_atual,
        "max_nsu": max_nsu,
        "documentos_baixados": total_docs,
        "notas_inseridas": total_notas,
        "eventos_processados": total_eventos,
        "ultimo_cstat": ultimo_cstat,
        "proxima_consulta_em": proxima_consulta,
        "mensagem": mensagem_final,
    }


class GerenciadorSyncCTe:
    """Gerencia a thread de sincronização CT-e para a interface web/desktop."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._estado = EstadoSyncCTe()
        self._evento_parar = threading.Event()
        self._thread: threading.Thread | None = None

    def obter_estado(self) -> dict:
        with self._lock:
            return self._estado.para_dict()

    def iniciar(
        self,
        *,
        ambiente: str,
        uf_autor: str,
        cnpjs: list[str],
        caminho_pfx: Path,
        senha_pfx: str,
        caminho_banco: Path,
    ) -> dict:
        with self._lock:
            if self._estado.em_execucao:
                raise RuntimeError("Já existe uma sincronização CT-e em andamento.")
            self._evento_parar.clear()
            self._estado = EstadoSyncCTe(
                em_execucao=True,
                ambiente=ambiente,
                status="EXECUTANDO",
                mensagem="Iniciando consulta no Ambiente Nacional do CT-e...",
            )

        self._thread = threading.Thread(
            target=self._executar_em_thread,
            kwargs={
                "ambiente": ambiente,
                "uf_autor": uf_autor,
                "cnpjs": cnpjs,
                "caminho_pfx": caminho_pfx,
                "senha_pfx": senha_pfx,
                "caminho_banco": caminho_banco,
            },
            daemon=True,
        )
        self._thread.start()
        return self.obter_estado()

    def solicitar_interrupcao(self) -> dict:
        self._evento_parar.set()
        with self._lock:
            self._estado.interrupcao_solicitada = True
            self._estado.mensagem = "Interrupção solicitada. Aguardando finalização do lote atual..."
            return self._estado.para_dict()

    def _executar_em_thread(
        self,
        *,
        ambiente: str,
        uf_autor: str,
        cnpjs: list[str],
        caminho_pfx: Path,
        senha_pfx: str,
        caminho_banco: Path,
    ) -> None:
        cliente = ClienteCTeDist(ambiente, caminho_pfx=caminho_pfx, senha_pfx=senha_pfx)
        total_docs = 0
        ultimo_status = "CONCLUIDO"
        ultima_msg = ""

        def on_prog(info: dict) -> None:
            with self._lock:
                self._estado.nsu_atual = info["nsu_atual"]
                self._estado.max_nsu = info["max_nsu"]
                self._estado.lotes_processados = info["lotes_processados"]
                self._estado.documentos_baixados = total_docs + info["documentos_baixados"]
                self._estado.ultimo_cstat = info["ultimo_cstat"]
                self._estado.mensagem = (
                    f"Lote {info['lotes_processados']} — NSU {info['nsu_atual']} / {info['max_nsu']}"
                )

        try:
            for cnpj in cnpjs:
                if self._evento_parar.is_set():
                    ultimo_status = "INTERROMPIDO"
                    ultima_msg = "Sincronização CT-e interrompida pelo usuário."
                    break
                with self._lock:
                    self._estado.cnpj_atual = cnpj
                res = sincronizar_empresa_cte(
                    cliente=cliente,
                    ambiente=ambiente,
                    uf_autor=uf_autor,
                    cnpj_consulta=cnpj,
                    caminho_banco=caminho_banco,
                    evento_parar=self._evento_parar,
                    ao_progredir=on_prog,
                )
                total_docs += res["documentos_baixados"]
                ultimo_status = res["status"]
                ultima_msg = res["mensagem"]
                with self._lock:
                    self._estado.nsu_atual = res["nsu_final"]
                    self._estado.max_nsu = res["max_nsu"]
                    self._estado.ultimo_cstat = res["ultimo_cstat"]
                    self._estado.proxima_consulta_em = res["proxima_consulta_em"]
        except Exception as exc:
            ultimo_status = "ERRO"
            ultima_msg = str(exc)
        finally:
            with self._lock:
                self._estado.em_execucao = False
                self._estado.documentos_baixados = total_docs
                self._estado.status = ultimo_status
                self._estado.mensagem = ultima_msg

"""Motor de sincronização incremental por NSU para NF-e (modelo 55) com proteção contra consumo indevido (cStat 656)."""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from telesys_nfse.banco.repositorios.nfe_repo import (
    DocumentoNFePronto,
    finalizar_log_sync_nfe,
    gravar_lote_nfe_atomico,
    iniciar_log_sync_nfe,
    obter_cursor_nfe,
    salvar_estado_cursor_nfe,
)
from telesys_nfse.nfe.cliente_dist import ClienteDistNFe, ErroDistNFe

# NT 2014.002 exige 1 hora (60 min); usamos 65 min de forma conservadora para evitar erro 656 por desvio de relógio
MINUTOS_ESPERA_CONSUMO_INDEVIDO = 65


@dataclass
class EstadoSyncNFe:
    em_execucao: bool = False
    ambiente: str = "homologacao"
    cnpj_atual: str | None = None
    nsu_inicial: int = 0
    nsu_atual: int = 0
    max_nsu: int = 0
    lotes_consultados: int = 0
    documentos_baixados: int = 0
    proxima_consulta_em: str | None = None
    ultimo_cstat: str | None = None
    interrupcao_solicitada: bool = False
    status: str = "OCIOSO"
    mensagem: str = "Pronto para sincronizar NF-e."

    def para_dict(self) -> dict:
        return asdict(self)


def _formatar_hora_local(iso_utc: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_utc)
        return dt.astimezone().strftime("%H:%M")
    except Exception:
        return iso_utc


def sincronizar_nfe_cnpj(
    *,
    cliente: ClienteDistNFe,
    ambiente: str,
    cnpj_consulta: str,
    c_uf_autor: str | None = None,
    caminho_banco: Path | None = None,
    parar_event: threading.Event | None = None,
    pausa_entre_lotes_s: float = 0.5,
    minutos_espera: int = MINUTOS_ESPERA_CONSUMO_INDEVIDO,
    agora_utc: datetime | None = None,
    on_progresso: Callable[[dict], None] | None = None,
) -> dict:
    """Sincroniza documentos NF-e via distNSU respeitando estritamente a regra de 1h da NT 2014.002."""
    parar = parar_event or threading.Event()
    agora_ref = agora_utc or datetime.now(timezone.utc)

    cursor = obter_cursor_nfe(ambiente, cnpj_consulta, caminho_banco, agora_utc=agora_ref)
    nsu_inicial = int(cursor["ultimo_nsu"])
    ultimo_nsu = nsu_inicial
    max_nsu = int(cursor["max_nsu"])

    # Trava persistida: se ainda está no período de espera (1h), NÃO chama a SEFAZ!
    if cursor["bloqueado_consumo_indevido"]:
        prox = cursor["proxima_consulta_em"]
        hora_txt = _formatar_hora_local(prox)
        msg = (
            f"Consulta temporariamente bloqueada para evitar consumo indevido (cStat 656). "
            f"Próxima consulta liberada às {hora_txt}."
        )
        return {
            "log_id": None,
            "ambiente": ambiente,
            "cnpj_consulta": cnpj_consulta,
            "nsu_inicial": nsu_inicial,
            "nsu_final": ultimo_nsu,
            "max_nsu": max_nsu,
            "lotes_consultados": 0,
            "documentos_baixados": 0,
            "status": "BLOQUEADO_AGUARDANDO",
            "ultimo_cstat": cursor.get("ultimo_cstat"),
            "proxima_consulta_em": prox,
            "mensagem": msg,
        }

    log_id = iniciar_log_sync_nfe(
        ambiente=ambiente,
        cnpj_consulta=cnpj_consulta,
        nsu_inicial=nsu_inicial,
        caminho_banco=caminho_banco,
    )

    lotes_consultados = 0
    total_docs = 0
    status_final = "CONCLUIDA"
    ultimo_cstat: str | None = None
    proxima_consulta_em: str | None = None
    mensagem_final = "Sincronização NF-e concluída."

    def calcular_proxima_consulta() -> str:
        base = agora_utc or datetime.now(timezone.utc)
        return (base + timedelta(minutes=minutos_espera)).isoformat()

    def notificar(msg: str) -> None:
        if on_progresso:
            on_progresso(
                {
                    "cnpj_atual": cnpj_consulta,
                    "nsu_inicial": nsu_inicial,
                    "nsu_atual": ultimo_nsu,
                    "max_nsu": max_nsu,
                    "lotes_consultados": lotes_consultados,
                    "documentos_baixados": total_docs,
                    "proxima_consulta_em": proxima_consulta_em,
                    "ultimo_cstat": ultimo_cstat,
                    "mensagem": msg,
                }
            )

    try:
        notificar(f"Consultando Ambiente Nacional NF-e a partir do NSU {ultimo_nsu}...")

        while True:
            if parar.is_set():
                status_final = "INTERROMPIDA"
                mensagem_final = f"Sincronização NF-e interrompida pelo usuário no NSU {ultimo_nsu}."
                break

            resposta = cliente.consultar_dist_nsu(
                cnpj=cnpj_consulta,
                ult_nsu=ultimo_nsu,
                c_uf_autor=c_uf_autor,
            )
            lotes_consultados += 1
            ultimo_cstat = resposta.cstat

            if resposta.cstat == "137":
                # Nenhum documento localizado -> trava obrigatória de 1h (NT 2014.002 item 3.11.4.1)
                proxima_consulta_em = calcular_proxima_consulta()
                salvar_estado_cursor_nfe(
                    ambiente=ambiente,
                    cnpj_consulta=cnpj_consulta,
                    ultimo_nsu=max(ultimo_nsu, resposta.ult_nsu),
                    max_nsu=max(max_nsu, resposta.max_nsu),
                    proxima_consulta_em=proxima_consulta_em,
                    ultimo_cstat="137",
                    caminho_banco=caminho_banco,
                )
                status_final = "CONCLUIDA"
                hora_txt = _formatar_hora_local(proxima_consulta_em)
                if total_docs == 0:
                    mensagem_final = (
                        f"Nenhum documento novo no Ambiente Nacional após o NSU {ultimo_nsu}. "
                        f"Próxima consulta liberada às {hora_txt}."
                    )
                else:
                    mensagem_final = (
                        f"Sincronização concluída até o NSU {ultimo_nsu} ({total_docs} documento(s)). "
                        f"Próxima consulta liberada às {hora_txt}."
                    )
                break

            if resposta.cstat == "656":
                # Consumo indevido -> trava obrigatória de 1h + alinhamento de ultNSU (NT 2014.002 v1.14)
                proxima_consulta_em = calcular_proxima_consulta()
                nsu_alinhado = max(ultimo_nsu, resposta.ult_nsu)
                ultimo_nsu = nsu_alinhado
                max_nsu = max(max_nsu, resposta.max_nsu, nsu_alinhado)
                salvar_estado_cursor_nfe(
                    ambiente=ambiente,
                    cnpj_consulta=cnpj_consulta,
                    ultimo_nsu=nsu_alinhado,
                    max_nsu=max_nsu,
                    proxima_consulta_em=proxima_consulta_em,
                    ultimo_cstat="656",
                    caminho_banco=caminho_banco,
                )
                status_final = "CONSUMO_INDEVIDO"
                hora_txt = _formatar_hora_local(proxima_consulta_em)
                mensagem_final = (
                    f"[656] Consumo indevido reportado pelo Ambiente Nacional ({resposta.xmotivo}). "
                    f"Cursor alinhado para o NSU {nsu_alinhado}. Próxima consulta liberada às {hora_txt}."
                )
                break

            if resposta.cstat != "138":
                salvar_estado_cursor_nfe(
                    ambiente=ambiente,
                    cnpj_consulta=cnpj_consulta,
                    ultimo_cstat=resposta.cstat,
                    caminho_banco=caminho_banco,
                )
                status_final = "REJEICAO"
                mensagem_final = resposta.mensagem_amigavel()
                break

            # cStat == "138": Documentos localizados
            docs_prontos = [
                DocumentoNFePronto(
                    nsu=d.nsu,
                    schema_xml=d.schema,
                    conteudo_tipo=d.conteudo_tipo,
                    xml_original=d.xml_original,
                )
                for d in resposta.documentos
            ]

            maior_doc_nsu = max((d.nsu for d in docs_prontos), default=ultimo_nsu)
            novo_ult_nsu = max(ultimo_nsu, resposta.ult_nsu, maior_doc_nsu)
            novo_max_nsu = max(max_nsu, resposta.max_nsu, novo_ult_nsu)

            chegou_ao_fim = (novo_ult_nsu >= novo_max_nsu) or (novo_ult_nsu <= ultimo_nsu)
            if chegou_ao_fim:
                proxima_consulta_em = calcular_proxima_consulta()

            res_lote = gravar_lote_nfe_atomico(
                ambiente=ambiente,
                cnpj_consulta=cnpj_consulta,
                documentos=docs_prontos,
                novo_ult_nsu=novo_ult_nsu,
                novo_max_nsu=novo_max_nsu,
                cstat="138",
                proxima_consulta_em=proxima_consulta_em,
                caminho_banco=caminho_banco,
            )

            total_docs += res_lote["documentos_inseridos"]
            ultimo_nsu = novo_ult_nsu
            max_nsu = novo_max_nsu

            if chegou_ao_fim:
                status_final = "CONCLUIDA"
                hora_txt = _formatar_hora_local(proxima_consulta_em or "")
                mensagem_final = (
                    f"Sincronização NF-e concluída até o NSU {ultimo_nsu} de {max_nsu} "
                    f"({total_docs} documento(s) baixado(s)). Próxima consulta liberada às {hora_txt}."
                )
                break

            notificar(
                f"Lote {lotes_consultados} salvo (NSU {ultimo_nsu} de {max_nsu}, "
                f"{total_docs} documento(s) baixado(s))..."
            )

            if pausa_entre_lotes_s > 0 and parar.wait(timeout=pausa_entre_lotes_s):
                status_final = "INTERROMPIDA"
                mensagem_final = f"Sincronização NF-e interrompida pelo usuário no NSU {ultimo_nsu}."
                break

    except ErroDistNFe as exc:
        status_final = "ERRO"
        mensagem_final = str(exc)
    except Exception as exc:
        status_final = "ERRO"
        mensagem_final = f"Erro inesperado na sincronização NF-e: {exc}"
    finally:
        finalizar_log_sync_nfe(
            log_id=log_id,
            nsu_final=ultimo_nsu,
            documentos_baixados=total_docs,
            notas_inseridas=0,
            eventos_processados=0,
            status=status_final,
            mensagem=mensagem_final,
            ultimo_cstat=ultimo_cstat,
            proxima_consulta_em=proxima_consulta_em,
            caminho_banco=caminho_banco,
        )
        notificar(mensagem_final)

    return {
        "log_id": log_id,
        "ambiente": ambiente,
        "cnpj_consulta": cnpj_consulta,
        "nsu_inicial": nsu_inicial,
        "nsu_final": ultimo_nsu,
        "max_nsu": max_nsu,
        "lotes_consultados": lotes_consultados,
        "documentos_baixados": total_docs,
        "status": status_final,
        "ultimo_cstat": ultimo_cstat,
        "proxima_consulta_em": proxima_consulta_em,
        "mensagem": mensagem_final,
    }


class GerenciadorSyncNFe:
    """Coordena execuções em segundo plano da sincronização NF-e (modelo 55)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._estado = EstadoSyncNFe()
        self._parar_event = threading.Event()
        self._thread: threading.Thread | None = None

    def obter_estado(self) -> dict:
        with self._lock:
            return self._estado.para_dict()

    def solicitar_interrupcao(self) -> dict:
        with self._lock:
            if not self._estado.em_execucao:
                return {"mensagem": "Nenhuma sincronização NF-e em andamento."}
            self._estado.interrupcao_solicitada = True
            self._estado.mensagem = "Interrupção solicitada. Finalizando lote atual..."
            self._parar_event.set()
            return {"mensagem": "Interrupção solicitada."}

    def iniciar(
        self,
        *,
        ambiente: str,
        cnpjs: list[str],
        c_uf_autor: str | None,
        caminho_pfx: Path,
        senha: str,
        caminho_banco: Path,
        pausa_entre_lotes_s: float = 0.5,
    ) -> dict:
        if not cnpjs:
            raise ValueError("Selecione ou cadastre ao menos um CNPJ para sincronizar NF-e.")

        with self._lock:
            if self._estado.em_execucao:
                raise RuntimeError("Já existe uma sincronização NF-e em andamento.")
            self._parar_event.clear()
            self._estado = EstadoSyncNFe(
                em_execucao=True,
                ambiente=ambiente,
                cnpj_atual=cnpjs[0],
                status="EM_ANDAMENTO",
                mensagem="Iniciando sincronização NF-e com o Ambiente Nacional...",
            )

        def _worker() -> None:
            resultados = []
            try:
                with ClienteDistNFe(ambiente=ambiente, caminho_pfx=caminho_pfx, senha=senha) as cliente:
                    for cnpj in cnpjs:
                        if self._parar_event.is_set():
                            break

                        def _atualizar(dados: dict) -> None:
                            with self._lock:
                                self._estado.cnpj_atual = dados["cnpj_atual"]
                                self._estado.nsu_inicial = dados["nsu_inicial"]
                                self._estado.nsu_atual = dados["nsu_atual"]
                                self._estado.max_nsu = dados["max_nsu"]
                                self._estado.lotes_consultados = dados["lotes_consultados"]
                                self._estado.documentos_baixados = dados["documentos_baixados"]
                                self._estado.proxima_consulta_em = dados["proxima_consulta_em"]
                                self._estado.ultimo_cstat = dados["ultimo_cstat"]
                                self._estado.mensagem = dados["mensagem"]

                        res = sincronizar_nfe_cnpj(
                            cliente=cliente,
                            ambiente=ambiente,
                            cnpj_consulta=cnpj,
                            c_uf_autor=c_uf_autor,
                            caminho_banco=caminho_banco,
                            parar_event=self._parar_event,
                            pausa_entre_lotes_s=pausa_entre_lotes_s,
                            on_progresso=_atualizar,
                        )
                        resultados.append(res)

                with self._lock:
                    self._estado.em_execucao = False
                    if resultados:
                        ultimo = resultados[-1]
                        self._estado.status = ultimo["status"]
                        self._estado.mensagem = ultimo["mensagem"]
                        self._estado.proxima_consulta_em = ultimo.get("proxima_consulta_em")
                        self._estado.ultimo_cstat = ultimo.get("ultimo_cstat")
                    else:
                        self._estado.status = "INTERROMPIDA"
                        self._estado.mensagem = "Sincronização interrompida."
            except Exception as exc:
                with self._lock:
                    self._estado.em_execucao = False
                    self._estado.status = "ERRO"
                    self._estado.mensagem = str(exc)

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()
        return self.obter_estado()

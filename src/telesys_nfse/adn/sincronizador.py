"""Motor de sincronização incremental por NSU com o ADN (com progresso, pausa e retomada)."""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from telesys_nfse.adn.cliente import (
    ClienteADN,
    ErroADN,
    ErroLimiteRequisicoes,
    descompactar_xml_adn,
)
from telesys_nfse.banco.repositorios.sync_repo import (
    DocumentoPronto,
    finalizar_log_sincronizacao,
    gravar_lote_atomico,
    iniciar_log_sincronizacao,
    obter_cursor_nsu,
)


@dataclass
class EstadoSincronizacao:
    em_execucao: bool = False
    ambiente: str = "producao_restrita"
    cnpj_atual: str | None = None
    cnpjs_total: int = 0
    cnpjs_concluidos: int = 0
    nsu_inicial: int = 0
    nsu_atual: int = 0
    lotes_consultados: int = 0
    documentos_baixados: int = 0
    notas_inseridas: int = 0
    eventos_processados: int = 0
    aguardando_retry_s: float = 0.0
    interrupcao_solicitada: bool = False
    status: str = "OCIOSO"
    mensagem: str = "Pronto para sincronizar."

    def para_dict(self) -> dict:
        return asdict(self)


def sincronizar_cnpj_nsu(
    *,
    cliente: ClienteADN,
    ambiente: str,
    cnpj_consulta: str,
    caminho_banco: Path | None = None,
    parar_event: threading.Event | None = None,
    pausa_entre_lotes_s: float = 0.5,
    max_tentativas_429: int = 3,
    on_progresso: Callable[[dict], None] | None = None,
) -> dict:
    """Executa a sincronização incremental por NSU para um CNPJ em um ambiente específico."""
    parar = parar_event or threading.Event()
    cursor = obter_cursor_nsu(ambiente, cnpj_consulta, caminho_banco)
    nsu_inicial = int(cursor["ultimo_nsu"])
    ultimo_nsu = nsu_inicial

    log_id = iniciar_log_sincronizacao(
        ambiente=ambiente,
        cnpj_consulta=cnpj_consulta,
        nsu_inicial=nsu_inicial,
        caminho_banco=caminho_banco,
    )

    lotes_consultados = 0
    total_docs = 0
    total_notas = 0
    total_eventos = 0
    tentativas_429 = 0
    status_final = "CONCLUIDA"
    mensagem_final = "Sincronização concluída sem novos documentos."

    def notificar(msg: str, retry_s: float = 0.0) -> None:
        if on_progresso:
            on_progresso(
                {
                    "cnpj_atual": cnpj_consulta,
                    "nsu_inicial": nsu_inicial,
                    "nsu_atual": ultimo_nsu,
                    "lotes_consultados": lotes_consultados,
                    "documentos_baixados": total_docs,
                    "notas_inseridas": total_notas,
                    "eventos_processados": total_eventos,
                    "aguardando_retry_s": retry_s,
                    "mensagem": msg,
                }
            )

    try:
        notificar(f"Consultando ADN a partir do NSU {ultimo_nsu}...")

        while True:
            if parar.is_set():
                status_final = "INTERROMPIDA"
                mensagem_final = f"Sincronização interrompida pelo usuário no NSU {ultimo_nsu}."
                break

            try:
                resposta = cliente.consultar_dfe_por_nsu(
                    ultimo_nsu=ultimo_nsu,
                    cnpj_consulta=cnpj_consulta,
                    lote=True,
                )
                tentativas_429 = 0
            except ErroLimiteRequisicoes as exc:
                tentativas_429 += 1
                if tentativas_429 > max_tentativas_429:
                    status_final = "ERRO"
                    mensagem_final = (
                        "O ADN limitou as requisições repetidamente (HTTP 429). "
                        f"Progresso salvo até o NSU {ultimo_nsu}; tente retomar em alguns minutos."
                    )
                    break

                notificar(
                    f"Limite de requisições atingido (HTTP 429). Aguardando {exc.retry_after_segundos:.0f}s antes de retomar...",
                    retry_s=exc.retry_after_segundos,
                )
                interrompido = parar.wait(timeout=exc.retry_after_segundos)
                if interrompido:
                    status_final = "INTERROMPIDA"
                    mensagem_final = f"Sincronização interrompida durante pausa HTTP 429 (NSU {ultimo_nsu})."
                    break
                continue

            lotes_consultados += 1
            status_proc = resposta.status_processamento.upper()

            if status_proc == "NENHUM_DOCUMENTO_LOCALIZADO":
                status_final = "CONCLUIDA"
                if total_docs == 0:
                    mensagem_final = f"Nenhum documento novo encontrado após o NSU {ultimo_nsu}."
                else:
                    mensagem_final = (
                        f"Sincronização concluída até o NSU {ultimo_nsu} "
                        f"({total_docs} documento(s), {total_notas} nota(s), {total_eventos} evento(s))."
                    )
                break

            if status_proc == "REJEICAO" or resposta.http_status == 400:
                status_final = "REJEICAO"
                mensagem_final = resposta.resumo_erros()
                break

            if not resposta.lote_dfe:
                status_final = "CONCLUIDA"
                mensagem_final = f"Fim da fila atingido no NSU {ultimo_nsu}."
                break

            # Descompacta todos os XMLs antes de abrir a transação SQLite
            docs_prontos: list[DocumentoPronto] = []
            for item in resposta.lote_dfe:
                xml_original = descompactar_xml_adn(item.arquivo_xml_b64 or "")
                docs_prontos.append(
                    DocumentoPronto(
                        nsu=item.nsu,
                        chave_acesso=item.chave_acesso,
                        tipo_documento=item.tipo_documento,
                        tipo_evento=item.tipo_evento,
                        xml_original=xml_original,
                        data_hora_geracao=item.data_hora_geracao,
                    )
                )

            maior_nsu_lote = max(d.nsu for d in docs_prontos)
            novo_nsu = max(ultimo_nsu, maior_nsu_lote)

            # Grava documentos + eventos + novo último NSU na MESMA transação
            resultado_lote = gravar_lote_atomico(
                ambiente=ambiente,
                cnpj_consulta=cnpj_consulta,
                documentos=docs_prontos,
                novo_ultimo_nsu=novo_nsu,
                caminho_banco=caminho_banco,
            )

            total_docs += resultado_lote["documentos_inseridos"]
            total_notas += resultado_lote["notas_inseridas"]
            total_eventos += resultado_lote["eventos_processados"]

            # Proteção defensiva contra loop infinito caso a API retorne o mesmo NSU
            if maior_nsu_lote <= ultimo_nsu:
                status_final = "CONCLUIDA"
                mensagem_final = (
                    f"Sincronização finalizada no NSU {ultimo_nsu} "
                    "(o lote retornado não avançou o cursor)."
                )
                break

            ultimo_nsu = novo_nsu
            notificar(
                f"Lote {lotes_consultados} salvo até o NSU {ultimo_nsu} "
                f"({total_docs} documento(s) baixado(s))."
            )

            if pausa_entre_lotes_s > 0:
                if parar.wait(timeout=pausa_entre_lotes_s):
                    status_final = "INTERROMPIDA"
                    mensagem_final = f"Sincronização interrompida pelo usuário no NSU {ultimo_nsu}."
                    break

    except ErroADN as exc:
        status_final = "ERRO"
        mensagem_final = str(exc)
    except Exception as exc:
        status_final = "ERRO"
        mensagem_final = f"Erro inesperado durante a sincronização: {exc}"
    finally:
        finalizar_log_sincronizacao(
            log_id=log_id,
            nsu_final=ultimo_nsu,
            documentos_baixados=total_docs,
            notas_inseridas=total_notas,
            eventos_processados=total_eventos,
            status=status_final,
            mensagem=mensagem_final,
            caminho_banco=caminho_banco,
        )
        notificar(mensagem_final)

    return {
        "log_id": log_id,
        "ambiente": ambiente,
        "cnpj_consulta": cnpj_consulta,
        "nsu_inicial": nsu_inicial,
        "nsu_final": ultimo_nsu,
        "lotes_consultados": lotes_consultados,
        "documentos_baixados": total_docs,
        "notas_inseridas": total_notas,
        "eventos_processados": total_eventos,
        "status": status_final,
        "mensagem": mensagem_final,
    }


class GerenciadorSincronizacao:
    """Coordena execuções em segundo plano, impedindo concorrência e expondo progresso."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._estado = EstadoSincronizacao()
        self._parar_event = threading.Event()
        self._thread: threading.Thread | None = None

    def obter_estado(self) -> dict:
        with self._lock:
            return self._estado.para_dict()

    def em_execucao(self) -> bool:
        with self._lock:
            return self._estado.em_execucao

    def solicitar_interrupcao(self) -> dict:
        with self._lock:
            if not self._estado.em_execucao:
                return {"mensagem": "Nenhuma sincronização está em andamento."}
            self._estado.interrupcao_solicitada = True
            self._estado.mensagem = "Interrupção solicitada. Finalizando lote atual..."
            self._parar_event.set()
            return {"mensagem": "Interrupção solicitada. O progresso até o último lote salvo será preservado."}

    def iniciar(
        self,
        *,
        ambiente: str,
        cnpjs: list[str],
        caminho_pfx: Path,
        senha: str,
        caminho_banco: Path,
        pausa_entre_lotes_s: float = 0.5,
    ) -> dict:
        if not cnpjs:
            raise ValueError("Selecione ou cadastre ao menos um CNPJ para sincronizar.")

        with self._lock:
            if self._estado.em_execucao:
                raise RuntimeError("Já existe uma sincronização em andamento.")

            self._parar_event.clear()
            self._estado = EstadoSincronizacao(
                em_execucao=True,
                ambiente=ambiente,
                cnpj_atual=cnpjs[0],
                cnpjs_total=len(cnpjs),
                cnpjs_concluidos=0,
                status="EM_ANDAMENTO",
                mensagem="Iniciando sincronização com o ADN...",
            )

        def _worker() -> None:
            resultados = []
            try:
                with ClienteADN(ambiente=ambiente, caminho_pfx=caminho_pfx, senha=senha) as cliente:
                    for idx, cnpj in enumerate(cnpjs):
                        if self._parar_event.is_set():
                            break

                        def _atualizar(dados: dict) -> None:
                            with self._lock:
                                self._estado.cnpj_atual = dados["cnpj_atual"]
                                self._estado.nsu_inicial = dados["nsu_inicial"]
                                self._estado.nsu_atual = dados["nsu_atual"]
                                self._estado.lotes_consultados = dados["lotes_consultados"]
                                self._estado.documentos_baixados = dados["documentos_baixados"]
                                self._estado.notas_inseridas = dados["notas_inseridas"]
                                self._estado.eventos_processados = dados["eventos_processados"]
                                self._estado.aguardando_retry_s = dados["aguardando_retry_s"]
                                self._estado.mensagem = dados["mensagem"]

                        res = sincronizar_cnpj_nsu(
                            cliente=cliente,
                            ambiente=ambiente,
                            cnpj_consulta=cnpj,
                            caminho_banco=caminho_banco,
                            parar_event=self._parar_event,
                            pausa_entre_lotes_s=pausa_entre_lotes_s,
                            on_progresso=_atualizar,
                        )
                        resultados.append(res)
                        with self._lock:
                            self._estado.cnpjs_concluidos = idx + 1

                with self._lock:
                    self._estado.em_execucao = False
                    self._estado.aguardando_retry_s = 0.0
                    if self._parar_event.is_set():
                        self._estado.status = "INTERROMPIDA"
                        self._estado.mensagem = "Sincronização interrompida. Você pode retomar do ponto onde parou."
                    elif any(r["status"] in ("ERRO", "REJEICAO") for r in resultados):
                        ultimo = next(r for r in reversed(resultados) if r["status"] in ("ERRO", "REJEICAO"))
                        self._estado.status = ultimo["status"]
                        self._estado.mensagem = ultimo["mensagem"]
                    else:
                        total_d = sum(r["documentos_baixados"] for r in resultados)
                        total_n = sum(r["notas_inseridas"] for r in resultados)
                        total_e = sum(r["eventos_processados"] for r in resultados)
                        self._estado.status = "CONCLUIDA"
                        self._estado.mensagem = (
                            f"Sincronização concluída ({total_d} documento(s), "
                            f"{total_n} nota(s), {total_e} evento(s))."
                        )
            except Exception as exc:
                with self._lock:
                    self._estado.em_execucao = False
                    self._estado.aguardando_retry_s = 0.0
                    self._estado.status = "ERRO"
                    self._estado.mensagem = str(exc)

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()
        return self.obter_estado()

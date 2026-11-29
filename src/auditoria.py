"""Auditoria das camadas: erros impedem a publicacao, avisos so ficam registrados."""
import logging

log = logging.getLogger("auditoria")


class Auditoria:
    def __init__(self):
        self.erros: list[str] = []
        self.avisos: list[str] = []
        self.conferidos = 0

    def exigir(self, condicao: bool, mensagem: str) -> None:
        """Se a condicao nao vale, registra um erro (nao interrompe as demais)."""
        self.conferidos += 1
        if not condicao:
            self.erros.append(mensagem)
            log.error("ERRO %s", mensagem)

    def avisar(self, condicao: bool, mensagem: str) -> None:
        """Se a condicao vale, registra um aviso."""
        if condicao:
            self.avisos.append(mensagem)
            log.warning("AVISO %s", mensagem)

    def aprovada(self) -> bool:
        log.info("AUDITORIA: %d verificações, %d erros, %d avisos",
                 self.conferidos, len(self.erros), len(self.avisos))
        for erro in self.erros:
            log.error("ERRO %s", erro)
        return not self.erros

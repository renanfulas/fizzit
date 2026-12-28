"""Download de áudio com respostas sintéticas do Chatwoot: sem rede."""

from __future__ import annotations

import io
import json
import urllib.request
from typing import Any
from urllib.parse import urlsplit

import pytest
from pydantic import SecretBytes, SecretStr

from connectors.chatwoot import ConfiguracaoDoChatwoot, SegredosDoChatwoot, build_chatwoot
from connectors.chatwoot.audio import Baixado, BaixadorChatwoot, formato_do_conteudo
from connectors.chatwoot.client import ChatwootClient, RespostaHTTP
from contracts.canal import DescricaoDoCanal
from contracts.examples.canal import DESCRICAO
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.transcricao import (
    AUDIO_FICTICIO,
    CONVERSA_FICTICIA,
    CenarioDoBaixador,
    casos_do_baixador,
)
from contracts.transcricao import (
    MAXIMO_DO_AUDIO,
    CodigoDaFalhaDeMidia,
    FalhaDeMidia,
    FormatoDeAudio,
)

BASE = "https://chatwoot.example.com"
PUBLICO = "https://publico.example.com"
CAIXA = "7"
CONVERSA = CONVERSA_FICTICIA.id
MENSAGEM, ANEXO = 1001, 1
ARQUIVO = f"{PUBLICO}/rails/active_storage/blobs/redirect/assinado/audio.ogg"


class _Resposta(io.BytesIO):
    def __init__(self, status: int, corpo: bytes) -> None:
        super().__init__(corpo)
        self.status = status


def _mensagem(**mudancas: Any) -> dict[str, Any]:
    anexo = {"id": ANEXO, "file_type": "audio", "data_url": ARQUIVO}
    anexo.update(mudancas.pop("anexo", {}))
    mensagem: dict[str, Any] = {
        "id": MENSAGEM,
        "conversation_id": int(CONVERSA),
        "inbox_id": int(CAIXA),
        "attachments": [anexo],
    }
    mensagem.update(mudancas)
    return mensagem


class Chatwoot:
    """API e armazenamento de mentira. ``pedidos`` guarda o que foi buscado."""

    def __init__(
        self,
        *,
        status: int = 200,
        mensagem: dict[str, Any] | None = None,
        arquivos: dict[str, Baixado] | None = None,
    ) -> None:
        self.status = status
        self.mensagem = _mensagem() if mensagem is None else mensagem
        self.arquivos = arquivos
        self.consultas: list[str] = []
        self.pedidos: list[str] = []

    def abrir(self, request: urllib.request.Request, timeout: float) -> RespostaHTTP:
        self.consultas.append(request.full_url)
        conversa = urlsplit(request.full_url).path.split("/conversations/")[1].split("/")[0]
        # Só a conversa do anexo o tem; a outra existe e está sem ele.
        lidas = [self.mensagem] if conversa == CONVERSA else []
        return _Resposta(self.status, json.dumps({"payload": lidas}).encode())

    def buscar(self, endereco: str, prazo: float) -> Baixado:
        self.pedidos.append(endereco)
        if self.arquivos is None:
            disco = f"{BASE}/rails/active_storage/disk/outro/audio.ogg"
            if "/blobs/redirect/" in endereco:
                return Baixado(302, destino=disco)
            return Baixado(200, corpo=AUDIO_FICTICIO.conteudo)
        return self.arquivos[endereco]

    def baixador(self) -> BaixadorChatwoot:
        client = ChatwootClient(BASE, "1", "token-ficticio", abrir=self.abrir)
        return BaixadorChatwoot(
            client, CONVERSA_FICTICIA.canal, base_url=BASE, inbox_id=CAIXA, buscar=self.buscar
        )


def _com_arquivo(baixado: Baixado) -> BaixadorChatwoot:
    primeiro = f"{BASE}{urlsplit(ARQUIVO).path}"
    return Chatwoot(arquivos={primeiro: baixado}).baixador()


_FALHAS = {
    CodigoDaFalhaDeMidia.INDISPONIVEL: Chatwoot(status=500).baixador(),
    CodigoDaFalhaDeMidia.INEXISTENTE: Chatwoot(mensagem=_mensagem(attachments=[])).baixador(),
    CodigoDaFalhaDeMidia.GRANDE_DEMAIS: _com_arquivo(
        Baixado(200, corpo=b"OggS" + b"0" * MAXIMO_DO_AUDIO)
    ),
    CodigoDaFalhaDeMidia.FORMATO_NAO_SUPORTADO: _com_arquivo(Baixado(200, corpo=b"#!AMR\n123")),
    CodigoDaFalhaDeMidia.RECUSADA: Chatwoot(status=401).baixador(),
}
CENARIO = CenarioDoBaixador(
    com_audio=Chatwoot().baixador(),
    sem_audio=Chatwoot(mensagem=_mensagem(anexo={"file_type": "image"})).baixador(),
    falhas=_FALHAS,
    outra_conversa=CONVERSA_FICTICIA.model_copy(update={"id": "43"}),
    midia=f"{MENSAGEM}-{ANEXO}",
)


@pytest.mark.parametrize("caso", casos_do_baixador(), ids=lambda c: c.nome)
def test_cumpre_o_contrato(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(CENARIO))


def _baixar(chatwoot: Chatwoot, midia: str = f"{MENSAGEM}-{ANEXO}") -> Any:
    return chatwoot.baixador().baixar(CONVERSA_FICTICIA, midia, prazo_em_segundos=5.0)


def test_busca_no_endereco_configurado_e_nao_no_publico() -> None:
    chatwoot = Chatwoot()
    assert _baixar(chatwoot) == AUDIO_FICTICIO
    assert [urlsplit(url).netloc for url in chatwoot.pedidos] == ["chatwoot.example.com"] * 2
    assert f"before={MENSAGEM + 1}" in chatwoot.consultas[0]


def test_nao_segue_redirecionamento_para_outro_endereco() -> None:
    primeiro = f"{BASE}{urlsplit(ARQUIVO).path}"
    fora = Baixado(302, destino="https://outro-lugar.example.net/audio.ogg")
    chatwoot = Chatwoot(arquivos={primeiro: fora})
    with pytest.raises(FalhaDeMidia) as erro:
        _baixar(chatwoot)
    assert erro.value.codigo is CodigoDaFalhaDeMidia.INDISPONIVEL
    assert chatwoot.pedidos == [primeiro]


@pytest.mark.parametrize(
    "destino",
    [
        "https://Chatwoot.Example.com/rails/active_storage/disk/outro/audio.ogg",
        "https://chatwoot.example.com:443/rails/active_storage/disk/outro/audio.ogg",
        "http://chatwoot.example.com/rails/active_storage/disk/outro/audio.ogg",
    ],
)
def test_maiuscula_e_porta_padrao_nao_mudam_o_endereco(destino: str) -> None:
    primeiro = f"{BASE}{urlsplit(ARQUIVO).path}"
    segundo = f"{BASE}/rails/active_storage/disk/outro/audio.ogg"
    chatwoot = Chatwoot(
        arquivos={
            primeiro: Baixado(302, destino=destino),
            segundo: Baixado(200, corpo=AUDIO_FICTICIO.conteudo),
        }
    )
    assert _baixar(chatwoot) == AUDIO_FICTICIO


def test_redirecionamento_sem_fim_para() -> None:
    primeiro = f"{BASE}{urlsplit(ARQUIVO).path}"
    chatwoot = Chatwoot(arquivos={primeiro: Baixado(302, destino=primeiro)})
    with pytest.raises(FalhaDeMidia):
        _baixar(chatwoot)
    assert len(chatwoot.pedidos) == 4


@pytest.mark.parametrize(
    "mensagem",
    [
        _mensagem(inbox_id=8),
        _mensagem(conversation_id=99),
        _mensagem(id=MENSAGEM - 1),
        _mensagem(anexo={"data_url": None}),
    ],
    ids=["outra caixa", "outra conversa", "mensagem apagada", "sem arquivo"],
)
def test_anexo_que_nao_e_o_pedido_e_inexistente(mensagem: dict[str, Any]) -> None:
    chatwoot = Chatwoot(mensagem=mensagem)
    with pytest.raises(FalhaDeMidia) as erro:
        _baixar(chatwoot)
    assert erro.value.codigo is CodigoDaFalhaDeMidia.INEXISTENTE
    assert chatwoot.pedidos == []


@pytest.mark.parametrize("midia", ["1001", "1001-1-2", "../1-1", "0-1", "1001-x"])
def test_id_de_midia_fora_do_formato_nao_consulta(midia: str) -> None:
    chatwoot = Chatwoot()
    with pytest.raises(FalhaDeMidia):
        _baixar(chatwoot, midia)
    assert chatwoot.consultas == []


def test_erro_nao_leva_a_excecao_original() -> None:
    chatwoot = Chatwoot(mensagem=_mensagem(attachments=1))  # o provedor mudou o formato
    with pytest.raises(FalhaDeMidia) as erro:
        _baixar(chatwoot)
    assert erro.value.__context__ is None
    assert erro.value.__cause__ is None


@pytest.mark.parametrize(
    ("conteudo", "formato"),
    [
        (b"OggS...", FormatoDeAudio.OGG),
        (b"fLaC...", FormatoDeAudio.FLAC),
        (b"RIFF0000WAVE", FormatoDeAudio.WAV),
        (b"RIFF0000WEBP", None),
        (b"\x1a\x45\xdf\xa3.", FormatoDeAudio.WEBM),
        (b"0000ftypM4A ", FormatoDeAudio.M4A),
        (b"0000ftypisom", FormatoDeAudio.MP4),
        (b"ID3...", FormatoDeAudio.MP3),
        (b"\xff\xfb\x90", FormatoDeAudio.MP3),
        (b"\xff\xf1\x50", None),  # AAC
        (b"#!AMR\n", None),
        (b"", None),
    ],
)
def test_formato_sai_do_conteudo(conteudo: bytes, formato: FormatoDeAudio | None) -> None:
    assert formato_do_conteudo(conteudo) is formato


def test_a_montagem_liga_o_baixador_da_caixa() -> None:
    chatwoot = Chatwoot()
    canal = build_chatwoot(
        DescricaoDoCanal.model_validate({**DESCRICAO, "canal": CONVERSA_FICTICIA.canal}),
        ConfiguracaoDoChatwoot(base_url=BASE, account_id="1", inbox_id=CAIXA),
        SegredosDoChatwoot(
            token=SecretStr("token-ficticio"),
            chave_marcador=SecretBytes(b"chave-ficticia-de-32-bytes-aqui!"),
            segredos_do_aviso=(SecretStr("segredo-ficticio"),),
        ),
        abrir=chatwoot.abrir,
        buscar=chatwoot.buscar,
    )
    midia = f"{MENSAGEM}-{ANEXO}"
    baixado = canal.baixador.baixar(CONVERSA_FICTICIA, midia, prazo_em_segundos=5.0)
    assert baixado == AUDIO_FICTICIO

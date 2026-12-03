"""
util.py — Utilitários, persistência e compiladores de texto.

Contém: constantes de configuração, funções de I/O (JSON),
formatadores de mensagem e compiladores do Hub Automático.
"""
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import feedparser
import requests

from apifinanceira import buscar_preco_coingecko, buscar_preco_hgbrasil

logger = logging.getLogger(__name__)
lock_io = threading.Lock()

# --- Configuração de Timeouts e Ativos ---
FEEDPARSER_TIMEOUT_SECONDS = 3
MOEDAS_FIAT = {"USD", "EUR", "GBP", "JPY", "ARS", "CHF", "AUD", "CAD", "CNY", "MXN"}
ARQUIVO_ALERTAS = 'memoria_alertas.json'
ARQUIVO_PREFERENCIAS = 'preferencias_usuarios.json'

# --- Estrutura Escalável de Alertas ---

class AlertaAtivo:
    """Classe para padronizar alertas de diferentes tipos de ativos."""
    
    def __init__(self, usuario_id: str, moeda: str, valor_alvo: float, tipo: str = "cripto"):
        """
        Args:
            usuario_id: ID do usuário no Telegram
            moeda: Símbolo do ativo (BTC, USD, PETR4)
            valor_alvo: Valor a ser monitorado
            tipo: Tipo de ativo ("cripto", "fiat", "acao")
        """
        self.usuario_id = usuario_id
        self.moeda = moeda
        self.valor_alvo = valor_alvo
        self.tipo = tipo
        self.criado_em = datetime.now(timezone.utc).isoformat()
    
    def para_dict(self) -> Dict[str, Any]:
        """Converte alerta para dicionário (para JSON)."""
        return {
            'usuario_id': self.usuario_id,
            'moeda': self.moeda,
            'valor_alvo': self.valor_alvo,
            'tipo': self.tipo,
            'criado_em': self.criado_em
        }
    
    @classmethod
    def de_dict(cls, dados: Dict[str, Any]) -> 'AlertaAtivo':
        """Reconstrói alerta a partir de dicionário."""
        return cls(
            dados['usuario_id'],
            dados['moeda'],
            dados['valor_alvo'],
            dados.get('tipo', 'cripto')
        )


# --- Fontes RSS disponíveis no Hub ---

FONTES_NOTICIAS = {
    "g1_economia": {
        "nome": "G1 Economia (Geral)",
        "url": "https://g1.globo.com/rss/g1/economia/"
    },
    "livecoins": {
        "nome": "Livecoins (Cripto)",
        "url": "https://livecoins.com.br/feed/"
    },
    "criptofacil": {
        "nome": "CriptoFácil",
        "url": "https://www.criptofacil.com/feed/"
    },
    "cointelegraph": {
        "nome": "CoinTelegraph",
        "url": "https://br.cointelegraph.com/rss"
    }
}


# --- Formatação e utilidades ---

def _hora_brasilia() -> int:
    """Retorna a hora atual no fuso horário de Brasília (UTC-3)."""
    return (datetime.now(timezone.utc) - timedelta(hours=3)).hour


def speak() -> str:
    """Retorna uma saudação baseada na hora do dia (horário de Brasília)."""
    hora_atual = _hora_brasilia()
    if hora_atual <= 12:
        return "Tenha um excelente dia! ☀️"
    if hora_atual <= 18:
        return "Boa tarde! 🌤️"
    return "Boa noite! 🌙"

def formatar_variacao(variacao_str):
    """
    Formata a variação percentual com emojis.
    """
    try:
        valor_limpo = str(variacao_str).replace(',', '.')
        valor = float(valor_limpo)
        if valor > 0:
            return f"🟢 +{valor_limpo}%"
        elif valor < 0:
            return f"🔴 {valor_limpo}%"
        else:
            return f"⚪ {valor_limpo}%"
    except (ValueError, AttributeError) as e:
        logger.error(f"Erro ao formatar variação: {e}")
        return f"{variacao_str}%"

TEXTO_AJUDA = '''  Consultas de Cotações:
/cotar [MOEDA] - Busca cotação de qualquer moeda
/fiat - Moedas nacionais (USD, EUR, GBP, JPY)
/cripto - Criptomoedas (BTC, ETH, LTC, DOGE)

⚙️ Hub Automático Pessoal:
/automatico - Abre o painel interativo de Jornal e Radar
/automoeda [SIGLA] - Cola uma moeda no seu radar

🚨 Alertas de Preço:
/alerta [MOEDA] [VALOR] - Ex: /alerta BTC 350000
/alertas - Lista seus alertas ativos
/excluir [MOEDA] - Remove um alerta

📰 Notícias:
/noticias - Menu de notícias do mercado

❓ Outros:
/ajuda - Mostra este menu
/sobre - Informações do bot
/explicar - Explica o funcionamento dos comandos do bot
/start - Menu principal
'''

MANUAL_COMANDOS = {
    "cotar": "🔍 */cotar [MOEDA]*\n\nBusca o preço em tempo real conectando as APIs adequadas (Cripto ou Fiat).\n💡 Exemplo prático: `/cotar BTC` ou `/cotar EUR`.",
    "automatico": "⚙️ */automatico*\n\nAbre o Painel Interativo.\nNele você liga e desliga o *Jornal Matinal* (que envia notícias com suas moedas no horário agendado) e o *Radar* (que envia o preço das suas moedas a cada 90 mins).",
    "automoeda": "🪙 */automoeda [MOEDA]*\n\nAssocia uma moeda de sua escolha às suas rotinas do /automatico. \n💡 Exemplo: `/automoeda ETH`.",
    "alerta": "🚨 */alerta [MOEDA] [VALOR]*\n\nCria um vigilante silencioso. O bot fica rastreando e avisa APENAS quando a moeda bater naquele alvo exato.\n💡 Exemplo: `/alerta BTC 350000`.",
    "alertas": "📋 */alertas*\n\nLista de forma enxuta todos os seus alertas ativos.",
    "excluir": "🗑️ */excluir [MOEDA]*\n\nApaga imediatamente um alerta e para de rastreá-lo.",
    "noticias": "📰 */noticias*\n\nAbre um painel de acesso rápido para puxar as últimas 5 manchetes das principais fontes financeiras (G1, Livecoins etc).",
    "bolsas": "💹 */bolsas*\n\nMostra as principais bolsas de valores e seus índices."
}



# --- Persistência em disco (JSON) ---

def _carregar_json(caminho: str, rotulo: str) -> Dict[str, Any]:
    """Carrega um dicionário de um arquivo JSON, retornando {} em caso de erro."""
    try:
        with open(caminho, 'r', encoding='utf-8') as arquivo:
            conteudo = arquivo.read().strip()
            if not conteudo:
                return {}
            dados = json.loads(conteudo)
            if not isinstance(dados, dict):
                logger.warning(f"{rotulo} com estrutura inválida, resetando.")
                return {}
            return dados
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as e:
        logger.error(f"❌ {caminho} corrompido, resetando: {e}")
        return {}
    except Exception as e:
        logger.error(f"❌ Erro ao carregar {rotulo}: {e}")
        return {}


def _salvar_json(caminho: str, dados: Dict[str, Any], rotulo: str) -> None:
    """Salva um dicionário em arquivo JSON de forma thread-safe."""
    with lock_io:
        try:
            with open(caminho, 'w', encoding='utf-8') as arquivo:
                json.dump(dados.copy(), arquivo, indent=2, ensure_ascii=False)
        except IOError as e:
            logger.error(f"❌ Erro de I/O ao salvar {rotulo}: {e}")
        except Exception as e:
            logger.error(f"❌ Erro inesperado ao salvar {rotulo}: {e}")


def carregar_alertas() -> dict:
    """Carrega alertas do disco. Reseta para vazio se o arquivo estiver corrompido."""
    return _carregar_json(ARQUIVO_ALERTAS, "alertas")


def salvar_memoria(alertas: Dict[str, Any]) -> None:
    """Salva alertas em disco com tratamento de erro específico."""
    _salvar_json(ARQUIVO_ALERTAS, alertas, "alertas")


def carregar_preferencias() -> Dict[str, Any]:
    """Carrega preferências do usuário com validação."""
    return _carregar_json(ARQUIVO_PREFERENCIAS, "preferências")


def salvar_preferencias(prefs: Dict[str, Any]) -> None:
    """Salva preferências do usuário com tratamento de erro específico."""
    _salvar_json(ARQUIVO_PREFERENCIAS, prefs, "preferências")


def buscar_preco_ativo(moeda: str, tipo: str = "cripto") -> Optional[float]:
    """
    Busca preço de ativo com roteamento inteligente.

    Args:
        moeda: Símbolo da moeda (BTC, USD, etc)
        tipo: Tipo de ativo ("cripto", "fiat" ou "acao")

    Returns:
        Preço em float ou None se indisponível
    """
    try:
        if tipo == "fiat" or moeda.upper() in MOEDAS_FIAT:
            return buscar_preco_hgbrasil(moeda)
        if tipo == "cripto":
            preco = buscar_preco_coingecko(moeda)
            if not preco and moeda.upper() == 'BTC':
                preco = buscar_preco_hgbrasil('BTC')
            return preco
        if tipo == "acao":
            logger.warning(f"Tipo 'acao' ainda não implementado para {moeda}")
            return None
    except Exception as e:
        logger.error(f"Erro ao buscar preço de {moeda} ({tipo}): {e}")
        return None
    return None


def _saudacao_jornal() -> str:
    """Retorna a saudação do jornal matinal conforme o horário de Brasília."""
    hora_atual = _hora_brasilia()
    if hora_atual <= 12:
        return "Aqui estão as notícias para começar seu dia! ☀️"
    if hora_atual <= 18:
        return "Vamos dar uma olhada nas notícias do dia? 🌤️"
    return "Confira as últimas notícias para fechar seu dia bem informado! 🌙"


def _formatar_cotacoes_favoritas(pref: Dict[str, Any], texto_indisponivel: str) -> str:
    """Formata a lista de cotações das moedas favoritas do usuário."""
    moedas = pref.get('moedas', [])
    if not moedas:
        return ""

    linhas = []
    tipos = pref.get('moedas_tipos', {})
    for moeda in moedas:
        preco = buscar_preco_ativo(moeda, tipos.get(moeda, 'cripto'))
        if preco:
            linhas.append(f"• {moeda}: R$ {preco:.2f}")
        else:
            linhas.append(f"• {moeda}: {texto_indisponivel}")
    return "\n".join(linhas) + "\n"


def compilar_jornal(chat_id: str, pref: Dict[str, Any]) -> str:
    """Compila jornal com notícias RSS e cotações de moedas favoritas."""
    fonte_chave = pref.get('jornal_fonte', 'g1_economia')
    fonte_info = FONTES_NOTICIAS.get(fonte_chave, FONTES_NOTICIAS['g1_economia'])
    url = fonte_info['url']
    nome_fonte = fonte_info['nome']

    texto = _saudacao_jornal() + "\n"

    try:
        resposta = requests.get(url, timeout=FEEDPARSER_TIMEOUT_SECONDS)
        feed = feedparser.parse(resposta.text)
        if feed.bozo:
            logger.warning(f"Feed RSS pode estar malformado: {url}")

        noticias = [
            f"🔹 {noticia.get('title', 'Sem título')} {noticia.get('link', '')}\n"
            for noticia in feed.entries[:3]
        ]
        if noticias:
            texto += "".join(noticias)
        else:
            texto += "⚠️ Nenhuma notícia disponível no momento.\n"
    except Exception as e:
        logger.error(f"Erro ao buscar RSS de {nome_fonte}: {e}")
        texto += "⚠️ Módulo de notícias indisponível hoje.\n"

    cotacoes = _formatar_cotacoes_favoritas(pref, "indisponível hoje.")
    if cotacoes:
        texto += f"\n *Suas Moedas Favoritas:*\n{cotacoes}"
    return texto


def compilar_radar(pref: Dict[str, Any]) -> Optional[str]:
    """Compila radar de mercado com cotações em tempo real."""
    cotacoes = _formatar_cotacoes_favoritas(pref, "indisponível.")
    if not cotacoes:
        return None
    return f"📡 *RADAR DE MERCADO (90 min)*\n\n{cotacoes}"

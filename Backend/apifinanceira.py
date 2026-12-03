import logging
import os

import requests
from cachetools import TTLCache, cached
from dotenv import load_dotenv

load_dotenv()

cache_fiat = TTLCache(maxsize=100, ttl=60)
cache_cripto = TTLCache(maxsize=100, ttl=60)

logger = logging.getLogger(__name__)

MAPA_COINGECKO = {
    'BTC': 'bitcoin',
    'ETH': 'ethereum',
    'DOGE': 'dogecoin',
    'LTC': 'litecoin',
    'MATIC': 'matic-network',
    'SOL': 'solana',
}


def _limpar_simbolo(simbolo: str) -> str:
    """Normaliza o símbolo da moeda removendo sufixo BRL e hífens."""
    return simbolo.upper().replace('BRL', '').replace('-', '').strip()


@cached(cache=cache_fiat)
def buscar_preco_hgbrasil(simbolo: str) -> float | None:
    """Busca o preço de moedas Fiat na HG Brasil."""
    url = "https://api.hgbrasil.com/finance"
    moeda_limpa = _limpar_simbolo(simbolo)
    parametros = {
        'key': os.getenv('HG_API_KEY'),
        'format': 'json',
        'fields': 'only_results,currencies',
    }

    try:
        resposta = requests.get(url, params=parametros, timeout=5)
        if resposta.status_code != 200:
            logger.warning(f"HG Brasil retornou erro {resposta.status_code}")
            return None

        currencies = resposta.json().get('currencies', {})
        if moeda_limpa in currencies:
            return float(currencies[moeda_limpa]['buy'])

        logger.warning(f"Moeda {moeda_limpa} não encontrada na HG Brasil.")
        return None
    except Exception as e:
        logger.error(f"Erro na comunicação com HG Brasil: {e}")
        return None


@cached(cache=cache_cripto)
def buscar_preco_coingecko(simbolo: str) -> float | None:
    """Busca o preço de criptomoedas na CoinGecko."""
    simbolo_limpo = _limpar_simbolo(simbolo)
    id_moeda = MAPA_COINGECKO.get(simbolo_limpo)

    if not id_moeda:
        logger.warning(f"Sigla '{simbolo_limpo}' não está mapeada para a CoinGecko.")
        return None

    url = "https://api.coingecko.com/api/v3/simple/price"
    parametros = {'ids': id_moeda, 'vs_currencies': 'brl'}
    chave_api_cg = os.getenv('COINGECKO_API_KEY')
    cabecalhos = {'x-cg-demo-api-key': chave_api_cg} if chave_api_cg else {}

    try:
        resposta = requests.get(url, params=parametros, headers=cabecalhos, timeout=5)
        if resposta.status_code != 200:
            logger.warning(f"CoinGecko retornou erro {resposta.status_code}")
            return None

        dados = resposta.json()
        if id_moeda in dados and 'brl' in dados[id_moeda]:
            return float(dados[id_moeda]['brl'])

        logger.warning(f"Preço de {id_moeda} não retornado pela CoinGecko.")
        return None
    except Exception as e:
        logger.error(f"Erro na comunicação com CoinGecko: {e}")
        return None



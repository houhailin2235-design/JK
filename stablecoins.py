"""Explicit USD stablecoin symbols for CEX alerts; never classify by ticker prefix."""
STABLECOINS=frozenset('USDT USD1 USDC FDUSD DAI USDS USDD TUSD USDP PYUSD USDE FRAX GUSD RLUSD'.split())
STABLE_DROP_PERCENT=5

def is_stablecoin(symbol):
    return isinstance(symbol,str) and symbol.upper() in STABLECOINS

def alert_threshold(alert):
    return STABLE_DROP_PERCENT if is_stablecoin(alert.get('symbol') or alert.get('token')) else 50

def spread_threshold(alert,cross=False):
    if is_stablecoin(alert.get('symbol') or alert.get('token')):return 20 if cross else 25
    return 50

def dex_drop_threshold(alert):
    return 25 if is_stablecoin(alert.get('symbol') or alert.get('token')) else 50

def dex_spread_reached(alert):
    gap=alert.get('indicative_spread_percent',0)
    return gap>25 if is_stablecoin(alert.get('symbol') or alert.get('token')) else gap>=50

def futures_drop_threshold(symbol):
    return 25 if is_stablecoin(symbol) else 50

def detector_config(config):
    return {**config,'windows':[[seconds,STABLE_DROP_PERCENT] for seconds,_ in config['windows']]}

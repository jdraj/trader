"""Ready-made lists of well-known symbols to pick from. A starting point, not a recommendation or an index."""

BASKETS = {
    "US shares": {"AAPL": "Apple", "MSFT": "Microsoft", "NVDA": "NVIDIA", "GOOGL": "Alphabet (Google)", "AMZN": "Amazon", "META": "Meta", "TSLA": "Tesla", "AVGO": "Broadcom",
                  "AMD": "AMD", "NFLX": "Netflix", "JPM": "JPMorgan Chase", "V": "Visa", "LLY": "Eli Lilly", "COST": "Costco", "BRK-B": "Berkshire Hathaway"},
    "Bursa Malaysia": {"1155.KL": "Maybank", "1295.KL": "Public Bank", "1023.KL": "CIMB", "5347.KL": "Tenaga Nasional", "5819.KL": "Hong Leong Bank", "1066.KL": "RHB Bank", "5225.KL": "IHH Healthcare",
                       "6033.KL": "Petronas Gas", "5183.KL": "Petronas Chemicals", "4863.KL": "Telekom Malaysia", "6947.KL": "CelcomDigi", "6012.KL": "Maxis", "5398.KL": "Gamuda", "8869.KL": "Press Metal", "4677.KL": "YTL"},
    "Hong Kong": {"0700.HK": "Tencent", "9988.HK": "Alibaba", "3690.HK": "Meituan", "1810.HK": "Xiaomi", "1211.HK": "BYD", "9618.HK": "JD.com", "0005.HK": "HSBC", "1299.HK": "AIA", "0388.HK": "Hong Kong Exchanges", "0941.HK": "China Mobile"},
    "Singapore": {"D05.SI": "DBS", "O39.SI": "OCBC", "U11.SI": "UOB", "Z74.SI": "Singtel", "C6L.SI": "Singapore Airlines", "S63.SI": "ST Engineering", "BN4.SI": "Keppel", "F34.SI": "Wilmar", "C38U.SI": "CapitaLand Integrated Commercial Trust"},
    "Funds": {"SPY": "S&P 500", "QQQ": "Nasdaq 100", "VT": "Whole world", "DIA": "Dow Jones", "IWM": "Smaller US companies", "SMH": "Chip makers", "XLE": "US energy", "XLF": "US banks and finance", "XLV": "US health care",
              "EEM": "Emerging markets", "TLT": "Long US government bonds", "GLD": "Gold"},
    "Forex": {"MYR=X": "US dollar in ringgit", "SGDMYR=X": "Singapore dollar in ringgit", "EURMYR=X": "Euro in ringgit", "GBPMYR=X": "British pound in ringgit", "EURUSD=X": "Euro in US dollars", "GBPUSD=X": "British pound in US dollars", "JPY=X": "US dollar in yen",
              "AUDUSD=X": "Australian dollar in US dollars", "CHF=X": "US dollar in Swiss francs", "CAD=X": "US dollar in Canadian dollars", "SGD=X": "US dollar in Singapore dollars", "CNY=X": "US dollar in yuan"},
    "Crypto": {"BTC-USD": "Bitcoin", "ETH-USD": "Ethereum", "SOL-USD": "Solana", "XRP-USD": "XRP", "BNB-USD": "BNB", "ADA-USD": "Cardano", "DOGE-USD": "Dogecoin", "LINK-USD": "Chainlink", "LTC-USD": "Litecoin", "AVAX-USD": "Avalanche"},
    "Commodities": {"GC=F": "Gold", "SI=F": "Silver", "HG=F": "Copper", "PL=F": "Platinum", "CL=F": "US crude oil", "BZ=F": "Brent crude oil", "NG=F": "Natural gas", "ZC=F": "Corn", "ZW=F": "Wheat", "ZS=F": "Soybeans", "KC=F": "Coffee"},
    "Indices": {"^GSPC": "S&P 500", "^IXIC": "Nasdaq Composite", "^DJI": "Dow Jones", "^VIX": "Expected US market swings (VIX)", "^KLSE": "FTSE Bursa Malaysia KLCI", "^HSI": "Hang Seng", "^STI": "Straits Times", "^N225": "Nikkei 225", "^FTSE": "FTSE 100", "^GDAXI": "DAX"},
}


def listing() -> list[dict]:
    return [{"name": name, "items": [{"symbol": s, "name": n} for s, n in items.items()]} for name, items in BASKETS.items()]

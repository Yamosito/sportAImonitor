from team_resolver import resolve_team
NHL_RU = {
    "ANA": "🦆 Анахайм", "BOS": "🐻 Бостон", "BUF": "⚔️ Баффало", "CGY": "🔥 Калгари",
    "CAR": "🌀 Каролина", "CHI": "🪶 Чикаго", "COL": "🏔 Колорадо", "CBJ": "💣 Коламбус",
    "DAL": "⭐️ Даллас", "DET": "🐙 Детройт", "EDM": "🛢 Эдмонтон", "FLA": "🐆 Флорида",
    "LAK": "👑 Лос-Анджелес", "MIN": "🌲 Миннесота", "MTL": "🇨🇦 Монреаль", "NSH": "🐯 Нэшвилл",
    "NJD": "😈 Нью-Джерси", "NYI": "🏝 Айлендерс", "NYR": "🗽 Рейнджерс", "OTT": "🛡 Оттава",
    "PHI": "🟠 Филадельфия", "PIT": "🐧 Питтсбург", "SJS": "🦈 Сан-Хосе", "SEA": "🦑 Сиэтл",
    "STL": "🎵 Сент-Луис", "TBL": "⚡️ Тампа-Бэй", "TOR": "🍁 Торонто", "UTA": "🦣 Юта",
    "VAN": "🐋 Ванкувер", "VGK": "⚔️ Вегас", "WSH": "🦅 Вашингтон", "WPG": "✈️ Виннипег"
}

FB_RU = {
    "Liverpool": "🔴 Ливерпуль", "Arsenal": "🔴 Арсенал", "Man City": "🩵 Манчестер Сити",
    "Manchester City": "🩵 Манчестер Сити", "Chelsea": "🔵 Челси", "Man Utd": "Манчестер Юнайтед", "Man United": "👹 Манчестер Юнайтед",
    "Manchester United": "👹 Манчестер Юнайтед", "Tottenham": "⚪️ Тоттенхэм", "Spurs": "⚪️ Тоттенхэм",
    "Newcastle": "🦓 Ньюкасл", "Aston Villa": "🦁 Астон Вилла", "Brighton": "🕊 Брайтон",
    "West Ham": "⚒ Вест Хэм", "Bournemouth": "🍒 Борнмут", "Fulham": "⚪️ Фулхэм",
    "Brentford": "🐝 Брентфорд", "Crystal Palace": "🦅 Кристал Пэлас", "C. Palace": "🦅 Кристал Пэлас", "C Palace": "🦅 Кристал Пэлас", "Wolves": "🐺 Вулверхэмптон",
    "Everton": "🔵 Эвертон", "Nottm Forest": "🌳 Ноттингем Форест", "Leicester": "🦊 Лестер",
    "Ipswich": "🚜 Ипсвич", "Southampton": "😇 Саутгемптон", "Leeds": "🦚 Лидс",
    "Coventry": "🐘 Ковентри", "Hull": "🐯 Халл Сити", "Hull City": "🐯 Халл Сити",
    "Real Madrid": "👑 Реал Мадрид", "Barcelona": "🔵🔴 Барселона", "Atletico Madrid": "🔴⚪️ Атлетико",
    "Athletic Club": "🦁 Атлетик Бильбао", "Real Sociedad": "🔵⚪️ Реал Сосьедад",
    "Real Betis": "🟢⚪️ Бетис", "Villarreal": "🟡 Вильярреал", "Valencia": "🦇 Валенсия",
    "Sevilla": "⚪️🔴 Севилья", "Girona": "🔴⚪️ Жирона", "Celta Vigo": "🩵 Сельта",
    "Osasuna": "🔴 Осасуна", "Mallorca": "👹 Мальорка", "Getafe": "🔵 Хетафе",
    "Rayo Vallecano": "⚡️ Райо Вальекано", "Rayo": "⚡️ Райо Вальекано", "Vallecano": "⚡️ Райо Вальекано", "Rayo Vallecano de Madrid": "⚡️ Райо Вальекано", "Espanyol": "🔵⚪️ Эспаньол", "Racing": "🟢⚪️ Расинг",
    "Bayern Munich": "🔴 Бавария", "Bayer Leverkusen": "💊 Байер", "Borussia Dortmund": "🐝 Боруссия Д",
    "RB Leipzig": "🐂 РБ Лейпциг", "Eintracht Frankfurt": "🦅 Айнтрахт Ф", "Stuttgart": "⚪️🔴 Штутгарт",
    "Freiburg": "🦅 Фрайбург", "Wolfsburg": "🐺 Вольфсбург", "Mainz": "🔴 Майнц",
    "FC Cologne": "🐐 Кёльн", "Cologne": "🐐 Кёльн", "Schalke": "Шальке 04", "Schalke 04": "Шальке 04", "Hamburg": "🔷 Гамбург",
    "Hamburger SV": "🔷 Гамбург", "Elversberg": "⚪️ Эльферсберг", "Werder Bremen": "🟢 Вердер",
    "Union Berlin": "🔴 Унион Берлин", "Augsburg": "🔴 Аугсбург", "Bochum": "🔵 Бохум",
    "Inter": "⚫️🔵 Интер", "AC Milan": "🔴⚫️ Милан", "Milan": "🔴⚫️ Милан",
    "Juventus": "🦓 Ювентус", "Napoli": "🩵 Наполи", "Atalanta": "⚫️🔵 Аталанта",
    "AS Roma": "🐺 Рома", "Roma": "🐺 Рома", "Lazio": "🦅 Лацио", "Fiorentina": "🟣 Фиорентина",
    "Bologna": "🔴🔵 Болонья", "Torino": "🐂 Торино", "Udinese": "⚪️⚫️ Удинезе",
    "Genoa": "🔴🔵 Дженоа", "Parma": "🟡🔵 Парма", "Como": "🔵 Комо", "Lecce": "🟡🔴 Лечче",
    "Cagliari": "🔴🔵 Кальяри", "Empoli": "🔵 Эмполи", "Verona": "🟡🔵 Верона",
    "PSG": "🗼 ПСЖ", "Paris Saint-Germain": "🗼 ПСЖ", "Monaco": "🇲🇨 Монако",
    "Marseille": "⚪️🩵 Марсель", "Lille": "🐶 Лилль", "Lyon": "🦁 Лион", "Nice": "🦅 Ницца",
    "Lens": "🟡🔴 Ланс", "Rennes": "🔴⚫️ Ренн", "Strasbourg": "🔵 Страсбур", "Nantes": "🟡 Нант"
}

def _translit(name: str) -> str:
    t = name.lower()
    for a, b in [("sh","ш"),("ch","ч"),("zh","ж"),("th","т"),("ck","к"),("qu","кв"),("ph","ф"),("oo","у"),("ee","и"),("ea","и"),("ou","ау"),("ow","оу"),("ay","эй")]:
        t = t.replace(a, b)
    m = {"a":"а","b":"б","c":"к","d":"д","e":"е","f":"ф","g":"г","h":"х","i":"и","j":"дж","k":"к","l":"л","m":"м","n":"н","o":"о","p":"п","q":"к","r":"р","s":"с","t":"т","u":"у","v":"в","w":"в","x":"кс","y":"и","z":"з"}
    return "".join(m.get(ch, ch) for ch in t).title()

def fmt_nhl(abbr: str) -> str:
    r = resolve_team(abbr)
    if r.get("sport") != "unknown": return r["name_ru"]
    return NHL_RU.get(abbr, abbr)

def fmt_fb(name: str) -> str:
    r = resolve_team(name)
    if r.get("sport") != "unknown": return r["name_ru"]
    if name in FB_RU:
        return FB_RU[name]
    return f"⚽️ {_translit(name)}"

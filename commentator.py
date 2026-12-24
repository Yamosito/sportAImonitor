import time, requests

STARS_RU = {
    "Michkov": "Мичков", "Barkey": "Барки", "Konecny": "Конекны", "Tippett": "Типпетт",
    "Raymond": "Реймонд", "Arvidsson": "Арвидссон", "Larkin": "Ларкин", "DeBrincat": "Дебринкет", "Seider": "Зайдер",
    "Kucherov": "Кучеров", "Point": "Пойнт", "Hagel": "Хэйгл", "Guentzel": "Генцел", "Hedman": "Хедман",
    "Kaprizov": "Капризов", "Boldy": "Болди", "Rossi": "Росси", "Zuccarello": "Цуккарелло",
    "Ovechkin": "Овечкин", "Strome": "Строум", "Protas": "Протас", "Wilson": "Уилсон", "Carlson": "Карлсон",
    "Panarin": "Панарин", "Zibanejad": "Зибанежад", "Fox": "Фокс", "Lafreniere": "Лафреньер", "Trocheck": "Трочек",
    "McDavid": "Макдэвид", "Draisaitl": "Драйзайтль", "Bouchard": "Бушар", "Hyman": "Хайман",
    "MacKinnon": "Маккиннон", "Rantanen": "Рантанен", "Makar": "Макар", "Necas": "Нечас", "Lehkonen": "Лехконен",
    "Matthews": "Мэттьюс", "Marner": "Марнер", "Nylander": "Нюландер", "Tavares": "Таварес",
    "Pastrnak": "Пастрняк", "Marchand": "Маршанд", "Zacha": "Заха", "Lindholm": "Линдхольм",
    "Crosby": "Кросби", "Malkin": "Малкин", "Rust": "Раст", "Rakell": "Ракелль", "Karlsson": "Карлссон",
    "Svechnikov": "Свечников", "Aho": "Ахо", "Jarvis": "Джарвис", "Gostisbehere": "Гостисбеер",
    "Bedard": "Бедард", "Hall": "Холл", "Bertuzzi": "Бертуцци", "Teravainen": "Теравяйнен",
    "Demidov": "Демидов", "Suzuki": "Сузуки", "Caufield": "Кофилд", "Slafkovsky": "Слафковски", "Hutson": "Хатсон",
    "Buchnevich": "Бучневич", "Kyrou": "Кайру", "Thomas": "Томас", "Holloway": "Холлоуэй",
    "Eichel": "Айкел", "Stone": "Стоун", "Dorofeyev": "Дорофеев", "Hertl": "Гертл", "Barbashev": "Барбашёв",
    "Reinhart": "Райнхарт", "Barkov": "Барков", "Tkachuk": "Ткачук", "Bennett": "Беннетт", "Verhaeghe": "Верхэге",
    "Hughes": "Хьюз", "Bratt": "Братт", "Hischier": "Хишир", "Meier": "Майер",
    "Robertson": "Робертсон", "Hintz": "Хинц", "Johnston": "Джонстон", "Duchene": "Дюшен",
    "Keller": "Келлер", "Schmaltz": "Шмальц", "Cooley": "Кули", "Guenther": "Гюнтер",
    "Celebrini": "Селебрини", "Toffoli": "Тоффоли", "Eklund": "Эклунд", "Granlund": "Гранлунд",
    "Connor": "Коннор", "Scheifele": "Шайфли", "Vilardi": "Виларди", "Morrissey": "Моррисси",
    "Forsberg": "Форсберг", "Marchessault": "Маршессо", "Stamkos": "Стэмкос", "Josi": "Йоси",
    "Thompson": "Томпсон", "Tuch": "Так", "Peterka": "Петерка", "Dahlin": "Далин",
    "Stutzle": "Штюцле", "Batherson": "Батерсон", "Giroux": "Жиру",
    "Kopitar": "Копитар", "Kempe": "Кемпе", "Fiala": "Фиала", "Byfield": "Байфилд",
    "McCann": "Макканн", "Stephenson": "Стивенсон", "Montour": "Монтур", "Wright": "Райт",
    "Horvat": "Хорват", "Barzal": "Барзал", "Nelson": "Нельсон", "Palmieri": "Палмьери",
    "Werenski": "Веренски", "Marchenko": "Марченко", "Monahan": "Монахан", "Fantilli": "Фантилли",
    "Huberdeau": "Юбердо", "Kadri": "Кадри", "Zary": "Зари", "Andersson": "Андерссон",
    "Pettersson": "Петтерссон", "Miller": "Миллер", "Boeser": "Бёзер", "Garland": "Гарланд",
    "Terry": "Терри", "Carlsson": "Карлссон", "Zegras": "Зеграс", "Vatrano": "Ватрано"
}

_NHL_LEADERS_CACHE = {}
_CACHE_TS = 0

def _ru_last_name(en_name: str) -> str:
    if en_name in STARS_RU:
        return STARS_RU[en_name]
    t = en_name.lower()
    for a, b in [("shch","щ"),("sch","щ"),("ch","ч"),("sh","ш"),("zh","ж"),("kh","х"),("ts","ц"),("yu","ю"),("ya","я"),("yo","ё"),("ck","к"),("qu","кв"),("ph","ф"),("th","т"),("oo","у"),("ee","и"),("ea","и"),("ou","ау"),("ow","оу"),("ay","эй"),("ey","ей")]:
        t = t.replace(a, b)
    m = {"a":"а","b":"б","c":"к","d":"д","e":"е","f":"ф","g":"г","h":"х","i":"и","j":"дж","k":"к","l":"л","m":"м","n":"н","o":"о","p":"п","q":"к","r":"р","s":"с","t":"т","u":"у","v":"в","w":"в","x":"кс","y":"и","z":"з"}
    return "".join(m.get(ch, ch) for ch in t).capitalize()

def get_nhl_leaders(abbr: str) -> str:
    global _NHL_LEADERS_CACHE, _CACHE_TS
    if time.time() - _CACHE_TS > 43200:
        _NHL_LEADERS_CACHE, _CACHE_TS = {}, time.time()
    if abbr in _NHL_LEADERS_CACHE:
        return _NHL_LEADERS_CACHE[abbr]
    host = "api-web." + "nhle" + ".com"
    try:
        r = requests.get(f"https://{host}/v1/club-stats/{abbr}/now", timeout=6)
        if r.status_code == 200:
            skaters = sorted(r.json().get("skaters", []), key=lambda x: x.get("points", 0), reverse=True)
            names = [f"{_ru_last_name(s.get('lastName', {}).get('default', ''))} ({s.get('points', 0)} очк.)" for s in skaters[:2] if s.get("lastName", {}).get("default")]
            _NHL_LEADERS_CACHE[abbr] = ", ".join(names)
            return _NHL_LEADERS_CACHE[abbr]
    except Exception:
        pass
    _NHL_LEADERS_CACHE[abbr] = ""
    return ""

def build_nhl_commentary(h_ab, a_ab, h_ru, a_ru, res, is_b2b_h, is_b2b_a, sp_h, sp_a, mkt, pr):
    h_clean = h_ru.split(" ", 1)[1] if (" " in h_ru and not h_ru[0].isalpha()) else h_ru
    a_clean = a_ru.split(" ", 1)[1] if (" " in a_ru and not a_ru[0].isalpha()) else a_ru
    xg, p1 = res["xg_est"], res["p_home"]
    h_stars, a_stars = get_nhl_leaders(h_ab), get_nhl_leaders(a_ab)

    if is_b2b_h and is_b2b_a:
        lead = f"Обе команды провели тяжёлые игры накануне (back-to-back), но «{h_clean}» выходит на домашний лёд без перелёта и традиционно надёжнее контролирует концовки против «{a_clean}»."
    elif is_b2b_a and not is_b2b_h:
        lead = f"«{a_clean}» играет второй матч за два дня после переезда — к третьему периоду у гостей накопится усталость, чем готовы воспользоваться свежие хозяева из «{h_clean}»."
    elif is_b2b_h and not is_b2b_a:
        lead = f"«{h_clean}» выходит на лёд без дня отдыха после вчерашней встречи, поэтому свежесть и скорость в концовке будут на стороне «{a_clean}»."
    elif xg >= 6.80:
        lead = f"Главный верховой матч игрового дня: колоссальный расчётный xG ({xg:.2f} шайбы) из-за открытого атакующего стиля обеих команд и частых ошибок в обороне."
    elif abs(p1 - 50.0) <= 1.5:
        lead = f"Битва двух сопоставимых по классу систем с абсолютно равным балансом сил (50/50) и высоким темпом атак (xG {xg:.2f}) — исход решат детали и реализация большинства."
    else:
        st_note = f" во главе с {h_stars}" if h_stars else ""
        lead = f"Высокий домашний темп «{h_clean}»{st_note}: хозяева стабильно создают много моментов в чужой зоне (xG {xg:.2f}), что даёт им рабочий перевес против «{a_clean}»."

    details = [
        f"• <b>Лидеры атаки:</b> {h_clean} — {h_stars or 'ровный состав'}; {a_clean} — {a_stars or 'ровный состав'}.",
        f"• <b>Игра в неравных составах:</b> «{h_clean}» реализует <b>{sp_h['pp']}%</b> удалений соперника (в меньшинстве нейтрализует <b>{sp_h['pk']}%</b> угроз); «{a_clean}» забивает в <b>{sp_a['pp']}%</b> розыгрышей лишнего (надёжность в меньшинстве — <b>{sp_a['pk']}%</b>).",
        f"• <b>Темп и тотал:</b> расчётный xG-баланс встречи составляет <b>{xg:.2f} шайбы</b>.",
        f"• <b>Расчёт модели:</b> статистический перевес на стороне исхода <b>{mkt} ({pr:.0f}%)</b>."
    ]
    return lead, "<br>".join(details)

def build_fb_commentary(league, h_ru, a_ru, res, mkt, pr):
    h_clean = h_ru.split(" ", 1)[1] if (" " in h_ru and not h_ru[0].isalpha()) else h_ru
    a_clean = a_ru.split(" ", 1)[1] if (" " in a_ru and not a_ru[0].isalpha()) else a_ru
    xg, p1, o25, oz, notes = res["xg_est"], res["p_home"], res["p_o25"], res["p_btts"], res["notes"]

    if "усталость хозяев" in notes:
        lead = f"«{h_clean}» играет в жёстком графике спустя пару дней после прошлого матча — ротация состава может сказаться на темпе во втором тайме против «{a_clean}»."
    elif "усталость гостей" in notes:
        lead = f"Гостям из «{a_clean}» предстоит непростой выезд на фоне плотного календаря, тогда как «{h_clean}» имел больше времени на подготовку и контроль мяча дома."
    elif p1 >= 70.0:
        lead = f"Доминирующий домашний темп «{h_clean}» и явный перекос в классе: хозяева превосходят «{a_clean}» по качеству создаваемых моментов (xG {xg:.2f}) и закономерно идут фаворитами встречи."
    elif xg >= 3.20:
        lead = f"Самый открытый атакующий сценарий тура ({league}): обе команды играют в агрессивный вертикальный футбол с высоким прессингом — расчётный xG ({xg:.2f}) говорит в пользу обмена голами."
    elif p1 >= 58.0:
        lead = f"Фактор своего поля и более сбалансированная атака дают «{h_clean}» рабочий перевес (xG {xg:.2f}) в матче против неуступчивого «{a_clean}»."
    else:
        lead = f"Равная по силе пара в рамках {league}: «{h_clean}» традиционно активен на своём поле, но «{a_clean}» регулярно отвечает острыми контратаками (ожидаемый xG {xg:.2f})."

    details = [
        f"• <b>График и тонус:</b> {notes}.",
        f"• <b>Атакующий потенциал:</b> модель закладывает <b>{xg:.2f} ожидаемых гола</b> на двоих.",
        f"• <b>Вероятности голов:</b> обе забьют — <b>{oz:.0f}%</b>, тотал больше 2.5 — <b>{o25:.0f}%</b>.",
        f"• <b>Расчёт модели:</b> оптимальный статистический вектор — <b>{mkt} ({pr:.0f}%)</b>."
    ]
    return lead, "<br>".join(details)

def build_khl_commentary(h_tm, a_tm, hs, aws, xg, mkt, pr):
    h_wr = hs["wins"] / max(1, hs["n"])
    a_wr = aws["wins"] / max(1, aws["n"])
    if mkt == "ТБ 5.5" or xg >= 6.0:
        lead = f"Ожидается открытый результативный хоккей (xG {xg:.2f}): «{h_tm}» на домашнем льду играет активно ({hs['gf']:.1f} шайбы за игру), а «{a_tm}» поддерживает высокий темп ({aws['gf']:.1f} шайбы)."
    elif mkt == "П1" and pr >= 55:
        lead = f"«{h_tm}» подходит к домашней игре в убедительном тонусе ({hs['wins']} из {hs['n']} побед) и за счёт контроля шайбы на своей площадке имеет перевес над «{a_tm}»."
    elif mkt == "П2" and pr >= 55:
        lead = f"Гости из «{a_tm}» набрали отличный ход ({aws['wins']} из {aws['n']} побед, {aws['gf']:.1f} шайбы за игру) и способны переиграть «{h_tm}» даже на выезде."
    elif mkt == "П2":
        lead = f"Близкая по силам встреча с небольшим статистическим перевесом «{a_tm}»: гости результативнее в последних играх ({aws['gf']:.1f} против {hs['gf']:.1f} шайбы) при xG {xg:.2f}."
    else:
        lead = f"Плотная и равная по текущей форме встреча (xG {xg:.2f}): «{h_tm}» опирается на фактор своего льда, но «{a_tm}» не уступает по качеству реализации."

    details = [
        f"• <b>Текущая форма:</b> {h_tm} — {hs['wins']}/{hs['n']} побед ({hs['gf']:.1f}:{hs['ga']:.1f}); {a_tm} — {aws['wins']}/{aws['n']} ({aws['gf']:.1f}:{aws['ga']:.1f}).",
        f"• <b>Ожидаемый тотал:</b> расчёт темпа встречи составляет <b>{xg:.2f} шайбы</b>.",
        f"• <b>Расчёт модели:</b> наибольший статистический перевес имеет вариант <b>{mkt} ({pr:.0f}%)</b>."
    ]
    return lead, "<br>".join(details)

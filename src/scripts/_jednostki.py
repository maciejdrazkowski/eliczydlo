"""Wycinanie brzmienia jednostki z tekstu aktu i rozdzielanie zmian zaznaczonych w tekście.

Zapis jednostki jest zgodny z `gramatyka.JEDNOSTKA`. Tekst aktu pochodzi z `akty/`, w tekście
jednolitym artykuł, ustęp, paragraf, punkt i załącznik zaczynają wiersz. Gdy wskazania nie da
się odczytać jednoznacznie, wycięcie zwraca `None`, a jednostkę ocenia agent. Treści nie
zgaduje się.
"""

import ast
import re
import tomllib
import unicodedata
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path

from eliczydlo.przepisy.gramatyka import JEDNOSTKA
from eliczydlo.silnik.podstawa import Podstawa

# Tekst jednolity oznacza zmiany nawiasami: `<` to treść dodana, `[` to treść uchylona.
_PREFIKS = r"[<\[]?"
_NAGLOWEK = {"art.": "Art.", "§": "§"}
# Kolejność poziomów zgadza się z gramatyką: artykuł, paragraf, ustęp, punkt.
_ZAGNIEZDZENIA = (
    ("art.",),
    ("§",),
    ("art.", "ust."),
    ("art.", "pkt"),
    ("art.", "ust.", "pkt"),
    ("§", "ust."),
    ("§", "pkt"),
    ("§", "ust.", "pkt"),
    ("art.", "§"),
    ("art.", "§", "ust."),
    ("art.", "§", "pkt"),
    ("art.", "§", "ust.", "pkt"),
)
_UST = re.compile(_PREFIKS + r"\d+[a-z]*\.(?:\s|$)")
# Nowe brzmienie ustępu i punktu stoi obok starego z tym samym numerem: `<1e.` i `[1e.`, `<3)` i `[3)`.
_NUMER_ZMIANY_UST = re.compile(r"[<\[](\d+[a-z]*)\.")
_NUMER_ZMIANY_PKT = re.compile(r"[<\[](\d+[a-z]*)\)")
_PUNKT = re.compile(_PREFIKS + r"\d+[a-z]*\)(?:\s|$)")
_WIERSZ_ZALACZNIKA = re.compile(_PREFIKS + r"\d+[a-z]*\s")
_KONIEC_ARTYKULU = re.compile(_PREFIKS + r"(?:Art\. |Rozdział |Dział |Oddział |Tytuł |Załącznik)")
_KONIEC_PARAGRAFU = re.compile(_PREFIKS + r"(?:§ |Art\. |Rozdział |Dział |Oddział |Tytuł |Załącznik)")
_KONIEC_ZALACZNIKA = re.compile(_PREFIKS + r"(?:Załącznik|Art\. )")
_KONIEC = {"art.": _KONIEC_ARTYKULU, "§": _KONIEC_PARAGRAFU}
# Nagłówek bez numeru to jedyny załącznik aktu, czyli `zał. 1`.
_ZALACZNIK = re.compile(_PREFIKS + r"\s*Załącznik(?:\s+nr\s+(\d+[a-z]*)(?=\s|$)|\s*$)")
_MARGINES = re.compile(r"\[margines:[^\]]*\]")
# Przypisy i margines mają nawiasy kwadratowe, ale nie są zmianą treści.
_ZNACZNIK = re.compile(r"<[^<>]*>|\[(?!margines:|przypis)[^\[\]]*\]")
# Data w marginesie bywa łamana przez PDF: „1.07. 2028 r.” albo z końcem wiersza po kropce.
_DATA_WEJSCIA = re.compile(r"z dn\.\s*(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})\s*r\.")
# Przypisy i nagłówki stron są w tekście PDF osobnymi wierszami, a nie częścią treści jednostki.
_PRZYPIS = re.compile(r"\[przypis\b")
# Przypis w środku wiersza, np. „[przypis 3)]”. Nie jest zmianą, więc nie liczy się do nawiasów.
_PRZYPIS_W_TEKSCIE = re.compile(r"\[przypis\b[^\[\]]*\]")
# Nawias, który nie trafił w parę: zostaje po zdjęciu marginesów, przypisów i poprawnych par.
_NIEPARA_NAWIASU = re.compile(r"[<>\[\]]")
# Przypis doklejony do numeru ustępu, np. „1.29) Zwalnia”. Usuwany tylko przy numerze wiersza, bo przypisy
# w środku zdania (`zm.3))`) zostają w zapisanych brzmieniach.
_PRZYPIS_PRZY_NUMERZE = re.compile(r"^((?:(?:Art\.|§) \d+[a-z]*\.\s+)?[<\[]?\d+[a-z]*\.)\d{1,3}\)(?=\s|$)")
# Przypis doklejony do numeru artykułu albo paragrafu, np. „Art. 113a.150) 1. Zwalnia się”. Numer ustępu idzie dalej w tym samym wierszu.
_PRZYPIS_PRZY_NAGLOWKU = re.compile(r"^((?:Art\. |§ )\d+[a-z]*\.)\d{1,3}\)(?=\s)")
_NAGLOWEK_STRONY = re.compile(r"Dz\. U\. \d{4} poz\. \d+$")
# Stopka wydawcy: data druku, ©Kancelaria Sejmu, numer przypisu na dole strony i numer strony. Nie jest treścią przepisu.
_STOPKA_PDF = re.compile(r"\d{4}-\d{2}-\d{2}\s+©Kancelaria Sejmu\s+(?:\d{1,3}\)\s+)?s\. \d+/\d+\s*")
# Litery wzoru z czcionki matematycznej z PDF, np. 𝑆 zamiast S. Po normalizacji to zwykłe litery.
_LITERY_WZORU = re.compile(r"[\U0001D400-\U0001D7FF]+")
# Wyraz dzielony przy końcu wiersza w PDF: „mate-\nmatyczną”. Dzielone są tylko małe litery po obu stronach.
# `pdftotext -layout` wcina kolejny wiersz spacjami, więc po nowej linii mogą być spacje przed resztą wyrazu.
_ROZDZIELONY_WYRAZ = re.compile(r"(?<=[a-ząćęłńóśźż])-\n[ \t]*(?=[a-ząćęłńóśźż])")
# Znaki, których nie ma w polskim tekście przepisu, a które powstają z błędnie odczytanej czcionki PDF, np. Ê zamiast ś.
ZNAKI_BLEDNEGO_KODOWANIA = frozenset("Êê∏à´")


def normalizuj_zrodlo(tekst: str) -> str:
    """Tekst aktu bez śmieci z PDF: stopek wydawcy, znaku kolejności bajtów i liter wzoru z czcionki matematycznej.

    `pdftotext -layout` wcina paragrafy, punkty i artykuły spacjami, a wzory dopasowania zaczynają się od początku
    wiersza. Spacje na brzegach wiersza więc znikają; w zapisanych brzmieniach ich nie ma.
    """
    bez_stopek = _STOPKA_PDF.sub("", _bez_naglowka_narzedzia(tekst.replace("\ufeff", "")))
    scalone = _ROZDZIELONY_WYRAZ.sub("", bez_stopek)
    litery = _LITERY_WZORU.sub(lambda litery: unicodedata.normalize("NFKC", litery.group()), scalone)
    return "\n".join(wiersz.strip() for wiersz in litery.split("\n"))


# Blok z początku tekstu w magazynie, który dopisuje pobieranie: tytuł, adres PDF i uwaga o źródle.
# To nie jest tekst aktu, więc nie wchodzi do brzmienia jednostki (`poz. N` to cały tekst obwieszczenia).
_NAGLOWEK_NARZEDZIA = re.compile(r"^(# (DU|MP) \d+ poz\. \d+ — tekst.*|ELI_TEXT_SOURCE_PDF=.*|UWAGA: text\.html .*|\s*)$")


def _bez_naglowka_narzedzia(tekst: str) -> str:
    """Usuwa blok nagłówka z początku tekstu; pierwsza linia, która nim nie jest, zaczyna tekst aktu."""
    linie = tekst.split("\n")
    poczatek = 0
    while poczatek < len(linie) and _NAGLOWEK_NARZEDZIA.match(linie[poczatek]):
        poczatek += 1
    return "\n".join(linie[poczatek:])


def zepsute_kodowanie(tekst: str) -> str | None:
    """Pierwszy znak z błędnego kodowania PDF w brzmieniu albo `None`, gdy brzmienie jest poprawne."""
    return next((znak for znak in tekst if znak in ZNAKI_BLEDNEGO_KODOWANIA), None)


def wytnij_jednostke(tekst: str, jednostka: str) -> str | None:
    """Brzmienie jednostki z tekstu aktu albo `None`, gdy tekst jej nie wskazuje jednoznacznie.

    Ustęp i punkt wycina się z artykułu albo paragrafu, który je zawiera. Bez ustępu wycina się
    cały artykuł albo paragraf. `zał. N` to cały załącznik, `zał. N poz. X` to wiersz załącznika,
    a `pkt N` i `poz. N` to cały obwieszczenie. Zapis poza gramatyką to błąd wywołania.
    """
    if JEDNOSTKA.fullmatch(jednostka) is None:
        raise ValueError(f"jednostka nie pasuje do gramatyki: {jednostka}")
    czesci = _czesci(jednostka)
    rodzaje = tuple(rodzaj for rodzaj, _ in czesci)
    wartosci = dict(czesci)
    linie = _linie_aktu(tekst)
    if rodzaje in (("pkt",), ("poz.",)):
        return _calosc(linie)
    if rodzaje == ("zał.",):
        zalacznik = _zalacznik(linie, wartosci["zał."])
        return None if zalacznik is None else _calosc(zalacznik)
    if rodzaje == ("zał.", "poz."):
        return _wiersz_zalacznika(linie, wartosci["zał."], wartosci["poz."])
    if rodzaje == ("§", "zał."):
        return _paragraf_zalacznika(linie, wartosci["zał."], wartosci["§"])
    if rodzaje in _ZAGNIEZDZENIA:
        return _przepis(linie, czesci)
    return None


def _niedomkniety_nawias(tekst: str) -> bool:
    """Czy zostaje `<`, `>`, `[` albo `]`, gdy zdjąć margines, przypisy i pary zmiany."""
    return _NIEPARA_NAWIASU.search(_ZNACZNIK.sub("", _PRZYPIS_W_TEKSCIE.sub("", _MARGINES.sub("", tekst)))) is not None


def rozdziel_brzmienia(tekst: str, *, data_z_artykulu: date | None = None) -> tuple[str, str | None, date | None]:
    """Brzmienie przed datą, brzmienie po dacie i data wejścia w życie zaznaczonej zmiany.

    Tekst bez `<...>`, `[...]` i marginesu wraca bez zmian jako `(tekst, None, None)`.
    Automat rozdziela zmiany tylko wtedy, gdy wszystkie marginesy podają tę samą datę.
    Inaczej rzuca `ValueError`, a o treści decyduje agent. Niedomknięty nawias też rzuca `ValueError`,
    bo zmiana może być rozpięta na kilka jednostek. Pusta część przed datą znaczy, że
    jednostki wcześniej nie było.

    Gdy wycinek ma zmiany, a żadnego marginesu w nim nie ma, data z `data_z_artykulu` (z `data_zmiany_z_artykulu`)
    zastępuje brakujący margines. Margines w wycinku ma pierwszeństwo.
    """
    if _niedomkniety_nawias(tekst):
        raise ValueError("zmiana w tekście ma niedomknięty nawias, rozdziela agent")
    marginesy = _MARGINES.findall(tekst)
    znaczniki = _ZNACZNIK.findall(tekst)
    if not marginesy and not znaczniki:
        return tekst, None, None
    daty = {_data_marginesu(margines) for margines in marginesy}
    if not marginesy and data_z_artykulu is not None:
        daty = {data_z_artykulu}
    if not znaczniki or len(daty) != 1:
        raise ValueError("zmiany w tekście nie mają jednej daty w marginesie, rozdziela agent")
    (data,) = daty
    bez_marginesow = _MARGINES.sub("", tekst)
    return _brzmienie(bez_marginesow, po_dacie=False), _brzmienie(bez_marginesow, po_dacie=True), data


# Stopka strony w tekście PDF, np. „Dziennik Ustaw – 25 – Poz. 226”. Przypisy strony stoją tuż nad nią.
_STOPKA_DZIENNIKA = re.compile(r"^Dziennik Ustaw\s.*Poz\. \d+\s*$")
_PRZYPIS_PDF = re.compile(r"^\d{1,3}\)\s")


def _bez_przypisow_strony(wiersze: list[str]) -> list[str]:
    """Usuwa przypisy pod tekstem strony: bloki zaczynające się od `N)` oddzielone pustym wierszem, tuż przed stopką.

    Przypis nie jest zmianą treści, a w tekście PDF stoi w tym samym układzie co punkty, więc bez usunięcia
    wycinek brałby go za drugi punkt o tym samym numerze. Blok, który nie zaczyna się od `N)`, zostaje w tekście.
    """
    usuniete: set[int] = set()
    for stopka, wiersz in enumerate(wiersze):
        if _STOPKA_DZIENNIKA.match(wiersz) is None:
            continue
        i = stopka - 1
        while i >= 0:
            while i >= 0 and wiersze[i].strip() == "":
                i -= 1
            if i < 0:
                break
            koniec = i
            while i - 1 >= 0 and wiersze[i - 1].strip() != "":
                i -= 1
            if _PRZYPIS_PDF.match(wiersze[i]) is None:
                break
            # Blok tuż za stopką poprzedniej strony to treść tej strony, a nie przypisy.
            poprzedni = i - 1
            while poprzedni >= 0 and wiersze[poprzedni].strip() == "":
                poprzedni -= 1
            if poprzedni >= 0 and _STOPKA_DZIENNIKA.match(wiersze[poprzedni]) is not None:
                break
            usuniete.update(range(i, koniec + 1))
            i -= 1
    return [wiersz for numer, wiersz in enumerate(wiersze) if numer not in usuniete]


def _linie_aktu(tekst: str) -> list[str]:
    """Wiersze tekstu aktu bez przypisów i nagłówków stron; wzory dopasowania działają na tych wierszach."""
    wiersze = [
        _PRZYPIS_PRZY_NAGLOWKU.sub(r"\1", _PRZYPIS_PRZY_NUMERZE.sub(r"\1", wiersz))
        for wiersz in _bez_przypisow_strony(normalizuj_zrodlo(tekst).splitlines())
        if _PRZYPIS.match(wiersz) is None and _NAGLOWEK_STRONY.match(wiersz) is None and _STOPKA_DZIENNIKA.match(wiersz) is None
    ]
    return _rozbij_ustepy(wiersze)


# Ustęp na początku wiersza: `2z.`, `<1e.`, `Art. 81. 1.` (nagłówek artykułu i pierwszy ustęp w jednym wierszu).
_UST_NA_POCZATKU = re.compile(_PREFIKS + r"(?:Art\. \d+[a-z]*\.\s+)?(\d+[a-z]*)\.(?:\s|$)")
# Ustęp w środku wiersza: odstęp po końcu zdania, potem numer.
_UST_W_SRODKU = re.compile(r"(?<=[.;:])(\s+)(?=([<\[]?)(\d+[a-z]*)\.\s)")
# Skróty z kropką przed liczbą: „10 zł. 2. …” to kwota, nie ustęp. Jednoliterowe nazwy też, np. „A. 2.”.
_SKROTY_PRZED_KROPKA = frozenset({"zł", "r", "tj", "np", "pkt", "ust", "art", "poz", "nr", "ww", "tzn", "itd", "itp", "lit", "gr", "dz", "m"})


def _klucz_ustepu(numer: str) -> tuple[int, str]:
    """Porządek ustępów: liczba, potem litery. `2z` < `2za` < `2zb` < `3`."""
    dopasowanie = re.fullmatch(r"(\d+)([a-z]*)", numer)
    if dopasowanie is None:
        raise ValueError(f"numer ustępu nie ma postaci cyfr i liter: {numer}")
    return int(dopasowanie.group(1)), dopasowanie.group(2)


def _skrot_przed_kropka(przed: str) -> bool:
    slowo = re.search(r"(\S+)\.$", przed)
    if slowo is None:
        return False
    token = slowo.group(1).lstrip("(\"„")
    return len(token) <= 1 or token.lower() in _SKROTY_PRZED_KROPKA


def _rozbij_ustepy(wiersze: list[str]) -> list[str]:
    """Ustęp zaczynający się w środku wiersza dostaje własny wiersz, żeby wycinanie go widziało.

    PDF składa ustęp po zdaniu poprzedniego: „… kalendarzowy. 2za. Podstawę …”. Taki znacznik przyjmuje się
    tylko po końcu zdania, gdy jest większy od poprzedniego ustępu i mniejszy od następnego ustępu zaczynającego
    wiersz. Odwołanie w zdaniu („ust. 2za”, „lub 2za”) nie stoi po kropce, a liczba po skrócie („zł.”) odpada
    osobno. Kolejność numerów odrzuca resztę, np. „2k” po „2zb”.
    """
    nastepny: list[tuple[int, str] | None] = [None] * len(wiersze)
    kolejny: tuple[int, str] | None = None
    for i in range(len(wiersze) - 1, -1, -1):
        nastepny[i] = kolejny
        poczatek = _UST_NA_POCZATKU.match(wiersze[i])
        if poczatek is not None:
            kolejny = _klucz_ustepu(poczatek.group(1))
    wynik: list[str] = []
    poprzedni: tuple[int, str] | None = None
    for i, wiersz in enumerate(wiersze):
        poczatek = _UST_NA_POCZATKU.match(wiersz)
        if poczatek is not None:
            poprzedni = _klucz_ustepu(poczatek.group(1))
        czesci: list[str] = []
        od = 0
        for srodek in _UST_W_SRODKU.finditer(wiersz):
            klucz = _klucz_ustepu(srodek.group(3))
            granica = nastepny[i]
            if poprzedni is None or klucz <= poprzedni:
                continue
            if granica is not None and klucz >= granica:
                continue
            if _skrot_przed_kropka(wiersz[: srodek.start()]):
                continue
            czesci.append(wiersz[od : srodek.start()])
            od = srodek.end()
            poprzedni = klucz
        czesci.append(wiersz[od:])
        wynik.extend(czesci)
    return wynik


def jednostka_nieobecna(tekst: str, jednostka: str) -> bool:
    """Czy w tekście jest przepis nadrzędny (artykuł albo paragraf), a jednostki albo jej nadrzędnego poziomu w nim nie ma.

    Starsze wydanie nie ma przepisu dodanego nowelizacją, więc tekst to rozstrzyga. Brak samego artykułu albo paragrafu
    to co innego i wtedy wycięcia nie uznaje się za nieobecne. Brak ustępu w artykule ciągnie za sobą punkt w tym ustępie,
    więc niżej też liczy się brak. Wskazanie, które nie daje jednego przepisu, jest w tekście, więc nie jest nieobecne.
    """
    czesci = _czesci(jednostka)
    rodzaje = tuple(rodzaj for rodzaj, _ in czesci)
    if len(czesci) < 2 or rodzaje not in _ZAGNIEZDZENIA:
        return False
    linie = _linie_aktu(tekst)
    for poziom in range(1, len(czesci)):
        nadrzedny = _przepis(linie, czesci[:poziom])
        if nadrzedny is None:
            return False
        if _przepis(linie, czesci[: poziom + 1]) is None:
            return not _wskazanie_w_tekscie(nadrzedny, czesci[poziom])
    return False


def _wskazanie_w_tekscie(tekst: str, wskazanie: tuple[str, str]) -> bool:
    """Czy jakiś wiersz tekstu zaczyna się od wskazania `rodzaj numer`, nawet gdy nie daje jednego przepisu."""
    rodzaj, numer = wskazanie
    if rodzaj in _NAGLOWEK:
        znacznik = re.escape(_NAGLOWEK[rodzaj]) + " " + re.escape(numer) + r"\."
    else:
        znacznik = re.escape(numer) + (r"\." if rodzaj == "ust." else r"\)")
    return re.search(rf"^{_PREFIKS}{znacznik}(?:\s|$)", tekst, re.MULTILINE) is not None


# Błędne kodowanie czcionki w magazynie tekstu, znane z porównania z późniejszymi wydaniami tego samego przepisu.
# Mapa działa tylko dla wskazanego tekstu jednolitego, bo te same znaki w innym akcie mogą być poprawne.
POPRAWKI_MAGAZYNU: dict[str, dict[int, str]] = {
    "DU/2002/1692": str.maketrans({"\u00e0": "\u0105", "\u00ca": "\u015b", "\u00ea": "\u017a", "\u220f": "\u0142", "\u00b4": "\u0119"}),
}


def popraw_magazyn(eli_tekstu: str, tekst: str) -> str:
    """Tekst z magazynu z poprawionym błędnym kodowaniem znanym dla tego wydania, bez zmian dla pozostałych."""
    mapa = POPRAWKI_MAGAZYNU.get(eli_tekstu)
    return tekst if mapa is None else tekst.translate(mapa)


# Margines zmiany, który wymienia ustępy i artykuł: „Zmiany w ust. 1, 1a i 2 w art. 103”, „nowe brzmienie pkt 2 i 3 w ust. 1 w art. 22a”.
_LISTA_USTEPOW = re.compile(r"ust\.\s*((?:\d+[a-z]*(?:,\s*|\s+i\s+|\s+oraz\s+)?)+)\s*w\s+art\.\s*(\d+[a-z]*)")


def data_zmiany_z_artykulu(tekst: str, jednostka: str) -> date | None:
    """Data zmiany ustępu, gdy jej margines stoi w artykule przed wycinkiem, a nie w nim.

    Bierze margines, który wymienia ten ustęp i artykuł. Gdy takich marginesów jest kilka z różnymi datami,
    albo wcale, wynik to `None`: o dacie rozstrzyga agent.
    """
    czesci = dict(_czesci(jednostka))
    artykul, ustep = czesci.get("art."), czesci.get("ust.")
    if artykul is None or ustep is None or tuple(rodzaj for rodzaj, _ in _czesci(jednostka))[:2] != ("art.", "ust."):
        return None
    linie = _linie_aktu(tekst)
    zakres = _zakres_przepisu(linie, _NAGLOWEK["art."], artykul, _KONIEC_ARTYKULU)
    if zakres is None:
        return None
    i, j, _ = zakres
    daty: set[date] = set()
    for margines in _MARGINES.findall("\n".join(linie[i:j])):
        for lista in _LISTA_USTEPOW.finditer(margines):
            if lista.group(2) == artykul and ustep in re.findall(r"\d+[a-z]*", lista.group(1)):
                try:
                    daty.add(_data_marginesu(margines))
                except ValueError:
                    return None
    return daty.pop() if len(daty) == 1 else None


def _czesci(jednostka: str) -> tuple[tuple[str, str], ...]:
    # Gramatyka daje parzystą liczbę słów: każde słowo kluczowe ma swoją wartość.
    slowa = jednostka.split(" ")
    return tuple((slowa[i], slowa[i + 1]) for i in range(0, len(slowa), 2))


def _calosc(linie: list[str]) -> str | None:
    tekst = "\n".join(linie).strip()
    return tekst or None


def _glebie(linie: list[str]) -> list[int]:
    """Głębokość przytoczenia „…” na początku każdego wiersza.

    Wiersz zaczęty w przytoczeniu nie zaczyna przepisu, bo numer w cudzym tekście nie jest numerem tego aktu.
    """
    wynik: list[int] = []
    glebia = 0
    for wiersz in linie:
        wynik.append(glebia)
        glebia = max(0, glebia + wiersz.count("„") - wiersz.count("”"))
    return wynik


def _pierwszy(linie: list[str], od: int, wzor: re.Pattern[str]) -> int | None:
    return next((i for i in range(od, len(linie)) if wzor.match(linie[i])), None)


def _odwolanie_zawiniete(linie: list[str], i: int) -> bool:
    """Czy wiersz `i` to numer po wierszu kończącym się skrótem, np. `w ust.` i `2.`: odwołanie zawinięte przez PDF."""
    j = i - 1
    while j >= 0 and linie[j] == "":
        j -= 1
    return j >= 0 and _skrot_przed_kropka(linie[j])


def _jedyny_poczatek(
    linie: list[str], glebie: list[int], pasuje: Callable[[str], bool], granice: tuple[re.Pattern[str], ...]
) -> int | None:
    """Wiersz na głębokości zero, który zaczyna ustęp, punkt albo załącznik; `None`, gdy takiego nie ma albo jest więcej.

    Przytoczenie („…”) nie zaczyna przepisu, bo numer w cudzym tekście nie jest numerem tego aktu. Stare i nowe
    brzmienie tego samego numeru, `[3)` i `<3)`, stoją obok siebie bez granicy między nimi i liczą się jako jedno miejsce.
    """
    kandydaci = [i for i, wiersz in enumerate(linie) if glebie[i] == 0 and pasuje(wiersz)]
    if len(kandydaci) > 1:
        kandydaci = [i for i in kandydaci if not _odwolanie_zawiniete(linie, i)]
    if len(kandydaci) == 1:
        return kandydaci[0]
    if len(kandydaci) != 2:
        return None
    pierwszy, drugi = kandydaci
    if {linie[pierwszy][:1], linie[drugi][:1]} != {"[", "<"}:
        return None
    if any(wzor.match(linie[i]) for i in range(pierwszy + 1, drugi) for wzor in granice):
        return None
    return pierwszy


def _zakres_przepisu(
    linie: list[str], naglowek: str, numer: str, koniec: re.Pattern[str]
) -> tuple[int, int, str] | None:
    """Wiersz przepisu, indeks za jego końcem i reszta wiersza po nagłówku; `None`, gdy przepisu nie ma albo jest więcej niż jeden.

    Nagłówek bez treści to wpis spisu treści i się nie liczy. Obwieszczenie o tekście jednolitym przytacza przed ustawą
    przepisy innych ustaw z własnymi numerami, więc przepis spoza przytoczenia ma pierwszeństwo. Gdy i tak zostaje
    więcej niż jeden, tekst nie mówi, który jest właściwy, i wynik to `None`.
    """
    wzor = re.compile(_PREFIKS + re.escape(naglowek) + " " + re.escape(numer) + r"\.")
    glebie = _glebie(linie)
    wlasne: list[tuple[int, int, str]] = []
    przytoczone: list[tuple[int, int, str]] = []
    for i, wiersz in enumerate(linie):
        dopasowanie = wzor.match(wiersz)
        if dopasowanie is None:
            continue
        # Koniec przepisu to nagłówek na tej samej głębokości albo płytszej. Artykuł cytowany w przytoczeniu nie kończy
        # artykułu, w którym stoi przytoczenie.
        koniec_zakresu = next(
            (k for k in range(i + 1, len(linie)) if glebie[k] <= glebie[i] and koniec.match(linie[k])),
            None,
        )
        j = len(linie) if koniec_zakresu is None else koniec_zakresu
        reszta = wiersz[dopasowanie.end() :].strip()
        if not reszta and not any(w.strip() for w in linie[i + 1 : j]):
            continue
        (przytoczone if glebie[i] else wlasne).append((i, j, reszta))
    # Niedomknięty cudzysłów w tekście aktu też daje głębokość, dlatego jedyny przepis „przytoczony” zostaje przyjęty.
    znalezione = wlasne or przytoczone
    return znalezione[0] if len(znalezione) == 1 else None


def _przepis(linie: list[str], poziomy: tuple[tuple[str, str], ...]) -> str | None:
    """Wycina kolejne poziomy, np. artykuł, potem ustęp, potem punkt, każdy w tekście poprzedniego."""
    wynik = linie
    cialo = linie
    for rodzaj, numer in poziomy:
        poziom = _poziom(cialo, rodzaj, numer)
        if poziom is None:
            return None
        wynik, cialo = poziom
    return _calosc(wynik)


def _poziom(linie: list[str], rodzaj: str, numer: str) -> tuple[list[str], list[str]] | None:
    """Wycinek z nagłówkiem i tekst, w którym szuka się poziomu niżej."""
    if rodzaj == "ust.":
        ustep = _ustep(linie, numer)
        return None if ustep is None else (ustep, ustep)
    if rodzaj == "pkt":
        punkt = _punkt(linie, numer)
        return None if punkt is None else (punkt, punkt)
    zakres = _zakres_przepisu(linie, _NAGLOWEK[rodzaj], numer, _KONIEC[rodzaj])
    if zakres is None:
        return None
    i, j, reszta = zakres
    # Numer ustępu bywa w tym samym wierszu co nagłówek artykułu: „Art. 113. 1. Zwalnia…”.
    return linie[i:j], ([reszta] if reszta else []) + linie[i + 1 : j]


def _ustep(cialo: list[str], numer: str) -> list[str] | None:
    wzor = re.compile(_PREFIKS + re.escape(numer) + r"\.(?:\s|$)")
    # Numer ustępu w przytoczeniu nie zaczyna ani nie kończy tego ustępu, bo to cudzy tekst.
    glebie = _glebie(cialo)
    start = _jedyny_poczatek(cialo, glebie, lambda wiersz: wzor.match(wiersz) is not None, (_UST,))
    if start is None:
        return None
    koniec = next(
        (
            i
            for i in range(start + 1, len(cialo))
            if glebie[i] == 0 and _UST.match(cialo[i]) and not _zmienia_ta_jednostke(cialo[i], numer, _NUMER_ZMIANY_UST)
        ),
        None,
    )
    return cialo[start : len(cialo) if koniec is None else koniec]


def _zmienia_ta_jednostke(wiersz: str, numer: str, wzor: re.Pattern[str]) -> bool:
    """Wiersz `<1e. ...>` albo `[1e. ...]` to zmiana tego samego ustępu, a nie początek następnego.

    Tekst jednolity pokazuje nowe brzmienie ustępu tuż pod starym, z tym samym numerem. Bez tego wycięcie
    kończyłoby ustęp przed nowym brzmieniem i nowa treść przepadała.
    """
    dopasowanie = wzor.match(wiersz)
    return dopasowanie is not None and dopasowanie.group(1) == numer


def _otwarte_nawiasy(linie: list[str]) -> str:
    """Nawiasy `[` i `<` otwarte w wierszach i jeszcze niezamknięte, w kolejności otwarcia."""
    zamykajace = {"]": "[", ">": "<"}
    stos: list[str] = []
    for znak in re.findall(r"[\[\]<>]", _MARGINES.sub("", "\n".join(linie))):
        if znak in "[<":
            stos.append(znak)
        elif stos and stos[-1] == zamykajace[znak]:
            stos.pop()
    return "".join(stos)


def _zamkniecie_bez_otwarcia(linie: list[str]) -> bool:
    """Czy wiersze zamykają `]` albo `>` bez otwarcia w tych samych wierszach."""
    zamykajace = {"]": "[", ">": "<"}
    stos: list[str] = []
    for znak in re.findall(r"[\[\]<>]", _MARGINES.sub("", "\n".join(linie))):
        if znak in "[<":
            stos.append(znak)
        elif not stos or stos[-1] != zamykajace[znak]:
            return True
        else:
            stos.pop()
    return False


def _punkt(cialo: list[str], numer: str) -> list[str] | None:
    wzor = re.compile(_PREFIKS + re.escape(numer) + r"\)(?:\s|$)")
    glebie = _glebie(cialo)
    start = _jedyny_poczatek(cialo, glebie, lambda wiersz: wzor.match(wiersz) is not None, (_PUNKT, _UST))
    if start is None:
        return None
    # Punkt kończy się przed następnym punktem albo ustępem. Litery i tiret są częścią punktu.
    # Nowe brzmienie tego punktu pod starym nie zaczyna następnego.
    koniec = next(
        (
            i
            for i in range(start + 1, len(cialo))
            if glebie[i] == 0
            and (_PUNKT.match(cialo[i]) or _UST.match(cialo[i]))
            and not _zmienia_ta_jednostke(cialo[i], numer, _NUMER_ZMIANY_PKT)
        ),
        None,
    )
    wycinek = cialo[start : len(cialo) if koniec is None else koniec]
    # Nawias otwarty w ustępie zamyka się w punkcie tylko wtedy, gdy punkt ma własne zamknięcie bez otwarcia, np. `tej ustawy.]`.
    # Wtedy wycięcie dostaje otwarcie z ustępu. Punkt bez takiego zamknięcia leży w bloku ustępu obowiązującego w całości.
    otwarte = _otwarte_nawiasy(cialo[:start])
    if otwarte and _zamkniecie_bez_otwarcia(wycinek):
        return [otwarte + wycinek[0], *wycinek[1:]]
    return wycinek


def _zalacznik(linie: list[str], numer: str) -> list[str] | None:
    def naglowek(wiersz: str) -> bool:
        dopasowanie = _ZALACZNIK.match(wiersz)
        if dopasowanie is None:
            return False
        nr = dopasowanie.group(1)
        return nr == numer or (nr is None and numer == "1")

    # Nagłówek załącznika zaczyna wiersz w całym akcie, a głębokości z początku aktu nie liczy się tu, bo
    # nagłówek pobierania zostawia cudzysłów otwarty i cały akt byłby w przytoczeniu.
    i = _jedyny_poczatek(linie, [0] * len(linie), naglowek, (_KONIEC_ZALACZNIKA,))
    if i is None:
        return None
    koniec = _pierwszy(linie, i + 1, _KONIEC_ZALACZNIKA)
    return linie[i : len(linie) if koniec is None else koniec]


def _wiersz_zalacznika(linie: list[str], numer: str, poz: str) -> str | None:
    zalacznik = _zalacznik(linie, numer)
    if zalacznik is None:
        return None
    # Tabele w tekście bywają spłaszczone do jednego wiersza. Wtedy wiersza nie widać i wycięcia nie ma.
    wzor = re.compile(_PREFIKS + re.escape(poz) + r"(?:\s|$)")
    kandydaci = [i for i, wiersz in enumerate(zalacznik) if wzor.match(wiersz)]
    if len(kandydaci) != 1:
        return None
    start = kandydaci[0]
    koniec = _pierwszy(zalacznik, start + 1, _WIERSZ_ZALACZNIKA)
    return _calosc(zalacznik[start : len(zalacznik) if koniec is None else koniec])


def _paragraf_zalacznika(linie: list[str], numer_zalacznika: str, numer: str) -> str | None:
    zalacznik = _zalacznik(linie, numer_zalacznika)
    if zalacznik is None:
        return None
    return _przepis(zalacznik, (("§", numer),))


def _data_marginesu(margines: str) -> date:
    dopasowania = _DATA_WEJSCIA.findall(margines)
    if len(dopasowania) != 1:
        raise ValueError(f"margines bez jednej daty wejścia w życie: {margines}")
    dzien, miesiac, rok = (int(czesc) for czesc in dopasowania[0])
    return date(rok, miesiac, dzien)


def _brzmienie(tekst: str, *, po_dacie: bool) -> str:
    """Tekst po dacie zostawia `<...>` bez nawiasów i kasuje `[...]`. Przed datą jest odwrotnie."""

    def zamien(znacznik: re.Match[str]) -> str:
        wartosc = znacznik.group(0)
        dodany = wartosc.startswith("<")
        return wartosc[1:-1] if dodany == po_dacie else ""

    wiersze = _ZNACZNIK.sub(zamien, tekst).split("\n")
    return "\n".join(wiersz for wiersz in wiersze if wiersz.strip()).strip()


# Pola `Podstawa`, które wolno podać w wywołaniu w regule. Cytat jest tylko dla człowieka.
_POLA_PODSTAWY = ("eli", "jednostka", "cytat")
# Wiersze danych, z których bierze się podstawy, i pola wersji, w których leżą.
_RODZAJE_DANYCH = ("fakt", "okres", "tabela", "termin")


def podstawy_regul(katalog: Path) -> tuple[tuple[str, Podstawa], ...]:
    """Stałe `Podstawa(...)` z `moduly/*/reguly*.py` i `moduly/*/podstawy*.py` pod `katalog`.

    Klucz to ścieżka pliku względem `katalog` i nazwa stałej; reguły starego rejestru idą z kluczem bez przedrostka
    (`podstawy_starego_rejestru`). `ast` nie liczy wartości, więc każdy
    argument musi być napisem w kodzie. Inny argument to błąd, a nie cicho pominięta podstawa.
    """
    pliki = sorted({*katalog.glob("moduly/*/reguly*.py"), *katalog.glob("moduly/*/podstawy*.py")})
    wynik: list[tuple[str, Podstawa]] = []
    for plik in pliki:
        drzewo = ast.parse(plik.read_text(encoding="utf-8"), filename=str(plik))
        for wezel in drzewo.body:
            stala = _stala_podstawy(wezel)
            if stala is None:
                continue
            nazwa, wywolanie = stala
            wynik.append((f"{plik.relative_to(katalog).as_posix()}:{nazwa}", _podstawa_z_wywolania(wywolanie, plik)))
    return (*wynik, *podstawy_starego_rejestru(katalog))


def podstawy_starego_rejestru(katalog: Path) -> tuple[tuple[str, Podstawa], ...]:
    """Klucz i podstawa każdej reguły `Regula(...)` w `podatki/rejestr_regul.py`, póki ten plik istnieje.

    Stary program liczy podatki prawdziwych firm z tego rejestru, więc jego podstawy idą do czujki obok
    `moduly`. Klucz to wartość stałej użytej w `klucz=`, bez przedrostka pliku. Brak pliku to brak wpisów.
    """
    plik = katalog / "podatki" / "rejestr_regul.py"
    if not plik.is_file():
        return ()
    drzewo = ast.parse(plik.read_text(encoding="utf-8"), filename=str(plik))
    stale: dict[str, str] = {}
    for wezel in drzewo.body:
        if (
            isinstance(wezel, ast.Assign)
            and len(wezel.targets) == 1
            and isinstance(wezel.targets[0], ast.Name)
            and isinstance(wezel.value, ast.Constant)
            and isinstance(wezel.value.value, str)
        ):
            stale[wezel.targets[0].id] = wezel.value.value
    wynik: list[tuple[str, Podstawa]] = []
    for wywolanie in ast.walk(drzewo):
        if not (isinstance(wywolanie, ast.Call) and isinstance(wywolanie.func, ast.Name) and wywolanie.func.id == "Regula"):
            continue
        argumenty = {slowo.arg: slowo.value for slowo in wywolanie.keywords}
        klucz_wezel = argumenty.get("klucz")
        if isinstance(klucz_wezel, ast.Name) and klucz_wezel.id in stale:
            klucz = stale[klucz_wezel.id]
        elif isinstance(klucz_wezel, ast.Constant) and isinstance(klucz_wezel.value, str):
            klucz = klucz_wezel.value
        else:
            raise ValueError(f"{plik.name}:{wywolanie.lineno}: klucz Regula nie jest stałą napisową")
        podstawy = argumenty.get("podstawy")
        if podstawy is None:
            continue
        if not isinstance(podstawy, (ast.Tuple, ast.List)):
            raise ValueError(f"{plik.name}:{wywolanie.lineno}: podstawy Regula nie są listą ani krotką")
        for element in podstawy.elts:
            if not (isinstance(element, ast.Call) and isinstance(element.func, ast.Name) and element.func.id == "Podstawa"):
                raise ValueError(f"{plik.name}:{element.lineno}: element podstaw Regula nie jest wywołaniem Podstawa")
            wynik.append((klucz, _podstawa_z_wywolania(element, plik)))
    return tuple(wynik)


def podstawy_danych(katalog: Path) -> tuple[tuple[str, Podstawa], ...]:
    """Klucz i podstawa każdej wersji faktów, okresów, tabel i terminów z `przepisy/dane/`.

    Wersja daje `od_podstawa` i każdą pozycję `podstawy`. Pytanie o dzień nie wchodzi, więc
    podstawa wygasłej wersji też jest na liście.
    """
    dane = katalog / "przepisy" / "dane"
    if not dane.is_dir():
        raise ValueError(f"brak katalogu danych przepisów: {dane}")
    wynik: list[tuple[str, Podstawa]] = []
    for plik in sorted(dane.glob("*.toml")):
        with plik.open("rb") as otwarty:
            zawartosc = tomllib.load(otwarty)
        for rodzaj in _RODZAJE_DANYCH:
            for wpis in _tablice(zawartosc, rodzaj):
                klucz = _napis(wpis, "klucz")
                for wersja in _tablice(wpis, "wersja"):
                    wynik.extend((klucz, p) for p in _podstawy_wersji(wersja))
    return tuple(wynik)


def _stala_podstawy(wezel: ast.stmt) -> tuple[str, ast.Call] | None:
    """Nazwa stałej i wywołanie `Podstawa(...)`, gdy instrukcja przypisuje taką stałą."""
    if isinstance(wezel, ast.Assign) and len(wezel.targets) == 1:
        cel: ast.expr = wezel.targets[0]
        wartosc: ast.expr | None = wezel.value
    elif isinstance(wezel, ast.AnnAssign):
        cel = wezel.target
        wartosc = wezel.value
    else:
        return None
    if not isinstance(cel, ast.Name) or not isinstance(wartosc, ast.Call):
        return None
    if isinstance(wartosc.func, ast.Name) and wartosc.func.id == "Podstawa":
        return cel.id, wartosc
    return None


def _podstawa_z_wywolania(wywolanie: ast.Call, plik: Path) -> Podstawa:
    if len(wywolanie.args) > len(_POLA_PODSTAWY):
        raise ValueError(f"{plik.name}:{wywolanie.lineno}: Podstawa ma za dużo argumentów")
    pola: dict[str, str] = {}
    for pole, argument in zip(_POLA_PODSTAWY, wywolanie.args):
        pola[pole] = _napis_argumentu(argument, plik, wywolanie.lineno)
    for slowo in wywolanie.keywords:
        nazwa = slowo.arg
        if nazwa is None or nazwa not in _POLA_PODSTAWY or nazwa in pola:
            raise ValueError(f"{plik.name}:{wywolanie.lineno}: Podstawa ma nieznany albo powtórzony argument {nazwa}")
        pola[nazwa] = _napis_argumentu(slowo.value, plik, wywolanie.lineno)
    if "eli" not in pola or "jednostka" not in pola:
        raise ValueError(f"{plik.name}:{wywolanie.lineno}: Podstawa bez eli albo jednostki")
    return Podstawa(eli=pola["eli"], jednostka=pola["jednostka"], cytat=pola.get("cytat", ""))


def _napis_argumentu(argument: ast.expr, plik: Path, wiersz: int) -> str:
    if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
        return argument.value
    raise ValueError(f"{plik.name}:{wiersz}: argument Podstawa nie jest napisem w kodzie")


def _podstawy_wersji(wersja: Mapping[str, object]) -> list[Podstawa]:
    surowe = _tablice(wersja, "podstawy")
    if "od_podstawa" in wersja:
        surowe = [_slownik(wersja, "od_podstawa"), *surowe]
    return [Podstawa(eli=_napis(p, "eli"), jednostka=_napis(p, "jednostka")) for p in surowe]


def _tablice(dane: Mapping[str, object], pole: str) -> list[Mapping[str, object]]:
    surowe = dane.get(pole, [])
    if not isinstance(surowe, list):
        raise ValueError(f"pole {pole} nie jest listą tabel")
    wynik: list[Mapping[str, object]] = []
    for wpis in surowe:
        if not isinstance(wpis, dict):
            raise ValueError(f"pole {pole} zawiera wpis, który nie jest tabelą")
        wynik.append(wpis)
    return wynik


def _slownik(dane: Mapping[str, object], pole: str) -> Mapping[str, object]:
    wartosc = dane.get(pole)
    if not isinstance(wartosc, dict):
        raise ValueError(f"pole {pole} nie jest tabelą")
    return wartosc


def _napis(dane: Mapping[str, object], pole: str) -> str:
    wartosc = dane.get(pole)
    if not isinstance(wartosc, str):
        raise ValueError(f"pole {pole} nie jest napisem")
    return wartosc

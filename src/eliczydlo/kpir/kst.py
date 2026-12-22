"""Słownik Klasyfikacji Środków Trwałych — nazwy grup jednocyfrowych.

Karta składnika majątku (ekran 19) pokazuje przy symbolu KŚT nazwę
grupy: `741-2` → „Środki transportu". W repozytorium nie było żadnego
słownika KŚT, więc symbol dało się wyłącznie wyświetlić, nigdy
rozwinąć.

To jest MODUŁ SŁOWNIKA, a nie tabela, i to jest decyzja. Grup jest
dziesięć, ich nazwy zmieniają się wyłącznie razem z rozporządzeniem, a
program niczego do nich nie dopisuje. Tabela w bazie kosztowałaby
migrację, zasianie i pytanie „co, jeśli ktoś wiersz skasuje", nie dając
w zamian niczego — inaczej niż `podatki/rejestr_regul.py`, gdzie treść
przepisu ma datę obowiązywania i bywa różna dla dwóch okresów tej samej
księgi.

Źródło: rozporządzenie Rady Ministrów z dnia 3 października 2016 r. w
sprawie Klasyfikacji Środków Trwałych (KŚT) — Dz.U. 2016 poz. 1864,
załącznik, podział na grupy 0–9.

Nazwy grup służą kartotece. Stawkę amortyzacji z Wykazu stawek
(załącznik nr 1 do ustawy o PIT) program bierze z rejestru reguł przez
`stawka_z_wykazu`: najdłuższy pasujący symbol (grupa, podgrupa albo
rodzaj) wygrywa, a gdy najdłuższy pasujący symbol ma dwie różne stawki
albo jest wierszem węższym niż rodzaj (kioski w 103), program odmawia
zamiast wybierać.

Modul nie jest walidatorem klasyfikacji: nie orzeka, czy symbol istnieje.
Sprawdza, czy da się odczytać grupę (`None` przy odmowie), i czy symbol
ma stawkę w Wykazie (odmowa `kpir.kst_bez_stawki`).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.bledy import KpirError
from eliczydlo.podatki import rejestr_regul

#: Grupy KŚT 2016 wraz z pełnym brzmieniem nazw z załącznika do
#: rozporządzenia. Nazwy są długie i takie zostają — skracanie ich
#: („Budynki") gubi to, co w nich rozstrzyga o przypisaniu składnika.
GRUPY: dict[str, str] = {
    "0": "Grunty",
    "1": (
        "Budynki i lokale oraz spółdzielcze prawo do lokalu użytkowego "
        "i spółdzielcze własnościowe prawo do lokalu mieszkalnego"
    ),
    "2": "Obiekty inżynierii lądowej i wodnej",
    "3": "Kotły i maszyny energetyczne",
    "4": "Maszyny, urządzenia i aparaty ogólnego zastosowania",
    "5": "Maszyny, urządzenia i aparaty specjalistyczne",
    "6": "Urządzenia techniczne",
    "7": "Środki transportu",
    "8": (
        "Narzędzia, przyrządy, ruchomości i wyposażenie, "
        "gdzie indziej niesklasyfikowane"
    ),
    "9": "Inwentarz żywy",
}


def nazwa_grupy(kst: str) -> str | None:
    """Nazwa grupy KŚT dla symbolu, albo `None`, gdy jej nie da się ustalić.

    Grupę niesie PIERWSZY ZNAK symbolu — `741-2`, `741`, `7` i `07`
    wskazują na tę samą grupę 7. Reszta symbolu (podgrupa, rodzaj,
    ewentualny sufiks po myślniku) jest tu bez znaczenia.

    `None` zwracane jest wtedy, gdy pierwszym znakiem nie jest cyfra —
    czyli dla symbolu pustego, dla białych znaków i dla wartości
    niematerialnych i prawnych, które KŚT-u nie mają w ogóle
    (`srodek_trwaly.rodzaj_skladnika = 'wnip'`, migracja 0022). Wołający
    pokazuje wtedy brak nazwy, a nie nazwę zastępczą: „Środki transportu"
    postawione przy licencji na oprogramowanie byłoby zdaniem
    nieprawdziwym w ewidencji, którą się kontroluje.
    """
    oczyszczony = kst.strip()
    if not oczyszczony:
        return None
    return GRUPY.get(oczyszczony[0])


#: Zespoły komputerowe: KŚT 2010 491 to KŚT 2016 487 w "Kluczu powiązań KŚT 2010 – KŚT 2016"
#: w załączniku do rozporządzenia Rady Ministrów z 18 listopada 2016 r. w sprawie KŚT (Dz.U. 2016
#: poz. 1864). Wykaz z ustawy o PIT (t.j. Dz.U. 2026 poz. 592) ma pozycję 487 po 30 % i nie ma 491.
#: Wykaz zna tylko symbole obowiązujące, więc stary symbol trzeba przekodować przed szukaniem stawki.
PRZEKODOWANIA_KST_2010: dict[str, str] = {"491": "487"}

#: Rodzaj samochodu osobowego w grupie 7 Wykazu (pozycja 07/20).
SYMBOL_SAMOCHOD_OSOBOWY = "741"

#: Samochody o napędzie elektrycznym: pozycja „pozostałe” Wykazu (18 %) obejmuje także osobowe, więc sam symbol
#: nie mówi, czy jest limit z art. 23 ust. 1 pkt 4 ustawy o PIT. Rozstrzyga kategoria podana przy przyjęciu.
SYMBOL_SAMOCHOD_ELEKTRYCZNY = "745"


def symbol_wykazu(kst: str) -> str:
    """Symbol, pod którym rodzaj figuruje w obowiązującym Wykazie stawek."""
    oczyszczony = kst.strip()
    return PRZEKODOWANIA_KST_2010.get(oczyszczony, oczyszczony)


def grunt_bez_wykazu(kst: str) -> bool:
    """Grunt z grupy 0 KŚT, którego symbolu nie ma w Wykazie stawek. Art. 22c pkt 1 ustawy o PIT
    wyłącza grunty z amortyzacji, więc przyjęcie z jakąkolwiek stawką jest odmową. Pozycje Wykazu
    w grupie 0 (plantacje) są amortyzowane i do tej odmowy nie wchodzą."""
    symbol = symbol_wykazu(kst)
    if not symbol.startswith("0"):
        return False
    return not any(symbol.startswith(w.symbol_kst) for w in rejestr_regul.WYKAZ_STAWEK_AMORTYZACYJNYCH)


def jest_samochod_osobowy(kst: str, kategoria_samochodu: str | None = None) -> bool:
    """Czy składnik to samochód osobowy (art. 23 ust. 1 pkt 4 ustawy o PIT): rodzaj 741 zawsze, a rodzaj 745
    wtedy, gdy przy przyjęciu podano kategorię samochodu osobowego."""
    symbol = symbol_wykazu(kst)
    if symbol.startswith(SYMBOL_SAMOCHOD_OSOBOWY):
        return True
    return symbol.startswith(SYMBOL_SAMOCHOD_ELEKTRYCZNY) and kategoria_samochodu is not None


def odpowiedz_samochod_osobowy(kst: str, kategoria_samochodu: str | None, odpowiedz: int | None) -> bool | None:
    """Czy składnik jest samochodem osobowym, gdy to wiadomo. `None` znaczy „nie zapytano”: KŚT 745 bez kategorii
    i bez odpowiedzi. Brak odpowiedzi nie jest odpowiedzią „nieosobowy”, więc wołający, który ma z tego limit, odmawia.

    `odpowiedz` to kolumna `srodek_trwaly.samochod_osobowy` (1 osobowy, 0 nieosobowy). KŚT 741 jest osobowy zawsze.
    KŚT 745 z kategorią jest osobowy, bo kategorię podaje się tylko dla samochodu osobowego."""
    symbol = symbol_wykazu(kst)
    if symbol.startswith(SYMBOL_SAMOCHOD_OSOBOWY):
        return True
    if not symbol.startswith(SYMBOL_SAMOCHOD_ELEKTRYCZNY):
        return False
    if kategoria_samochodu is not None:
        return True
    if odpowiedz is None:
        return None
    return bool(odpowiedz)


def _pasujace_wiersze(kst: str, na_dzien: date) -> list[rejestr_regul.WierszWykazu]:
    """Wiersze Wykazu, których symbol jest początkiem symbolu KŚT. Odmowa, gdy Wykaz nie
    obowiązuje na dzień albo gdy symbolu nie ma w Wykazie."""
    if na_dzien < rejestr_regul.WYKAZ_STAWEK_OBOWIAZUJE_OD:
        raise KpirError(
            f"Wykaz stawek amortyzacyjnych nie obowiązuje na dzień {na_dzien.isoformat()}, "
            "więc stawki dla KŚT program nie zna. Podaj stawkę wprost.",
            kod="kpir.kst_bez_stawki",
        )
    symbol = symbol_wykazu(kst)
    pasujace = [
        w for w in rejestr_regul.WYKAZ_STAWEK_AMORTYZACYJNYCH if symbol.startswith(w.symbol_kst)
    ]
    if not pasujace:
        raise KpirError(
            f"Symbol KŚT {kst!r} nie ma stawki w Wykazie stawek amortyzacyjnych. "
            "Podaj stawkę wprost.",
            kod="kpir.kst_bez_stawki",
        )
    return pasujace


def wiersze_wykazu(kst: str, na_dzien: date) -> list[rejestr_regul.WierszWykazu]:
    """Wiersze Wykazu pasujące do symbolu, a pusta lista, gdy Wykaz symbolu nie zna albo nie
    obowiązuje na dzień. Wtedy nie ma z czym porównać stawki podanej wprost, więc to nie odmowa."""
    try:
        return _pasujace_wiersze(kst, na_dzien)
    except KpirError as blad:
        if blad.kod == "kpir.kst_bez_stawki":
            return []
        raise


def _zwezony(w: rejestr_regul.WierszWykazu, symbol: str) -> bool:
    """Czy wiersz daje odmowę bez stawki wprost dla tego symbolu. Wiersz z `reszta` (2, 46, 47)
    obejmuje resztę rodzaju, więc dla dłuższego symbolu pod nim jest zwykłą stawką. Odmawia tylko,
    gdy zapytany symbol to jego własny symbol: rodzaj z wyjątkami nie ma stawki dla samego symbolu."""
    return w.wezszy_niz_rodzaj and not (w.reszta and symbol != w.symbol_kst)


def _reszta(symbol: str, pasujace: list[rejestr_regul.WierszWykazu]) -> list[rejestr_regul.WierszWykazu]:
    """Wiersze, które dają resztę rodzaju dla tego symbolu: niezwężone, a wiersz z `wyjatki` (np. 47)
    nie dotyczy symbolu, który sam jest wyjątkiem (np. 472). Wtedy reszta przechodzi do wyższego wiersza."""
    return [
        w
        for w in pasujace
        if not _zwezony(w, symbol) and not any(symbol.startswith(x) for x in w.wyjatki)
    ]


def _stawki_symbolu(kst: str, na_dzien: date) -> set[Decimal]:
    """Stawki wierszy o najdłuższym symbolu Wykazu, który jest początkiem symbolu KŚT. Wiersz węższy
    niż rodzaj (`wezszy_niz_rodzaj`, np. kioski w 103) jest odmową: jego stawka nie należy do całego rodzaju."""
    pasujace = _pasujace_wiersze(kst, na_dzien)
    najdluzszy = max(len(w.symbol_kst) for w in pasujace)
    najlepsze = [w for w in pasujace if len(w.symbol_kst) == najdluzszy]
    symbol = symbol_wykazu(kst)
    wezsze = [w for w in najlepsze if _zwezony(w, symbol)]
    if wezsze:
        raise KpirError(
            _komunikat_wezszego_wyjatku(kst, wezsze, pasujace),
            kod="kpir.kst_wezszy_wyjatek",
        )
    return {w.stawka for w in najlepsze}


def stawka_z_wykazu(kst: str, na_dzien: date) -> Decimal:
    """Roczna stawka amortyzacyjna z Wykazu dla symbolu KŚT na dany dzień.

    Bierze najdłuższy symbol Wykazu, który jest początkiem symbolu KŚT.
    Gdy ten najdłuższy symbol występuje w dwóch pozycjach z różnymi
    stawkami (np. 745: 14 % i 18 %), program nie wybiera: odmawia, a
    stawkę podaje wołający wprost. Wiersz węższy niż rodzaj (`wezszy_niz_rodzaj`,
    np. kioski w 103) też jest odmową: jego stawka nie należy do całego rodzaju.
    Brak symbolu w Wykazie to odmowa, nigdy stawka domyślna."""
    kandydaci = _stawki_symbolu(kst, na_dzien)
    if len(kandydaci) > 1:
        opcje = ", ".join(f"{(s * 100).normalize():f} %" for s in sorted(kandydaci))
        raise KpirError(
            f"Symbol KŚT {kst!r} ma w Wykazie różne stawki ({opcje}) zależnie od "
            "rodzaju składnika. Program nie wybiera między nimi: podaj stawkę wprost.",
            kod="kpir.kst_niejednoznaczny",
        )
    return kandydaci.pop()


def stawka_obnizki_odniesienia(kst: str, na_dzien: date, samochod_osobowy: bool) -> Decimal:
    """Stawka Wykazu, od której liczy się obniżka stawki (art. 22i ust. 5 ustawy o PIT, art. 16i ust. 5 CIT).

    Symbol z jedną stawką to ta stawka. Symbol z dwiema (745: trolejbusy i samochody ciężarowe 14 %,
    pozostałe samochody 18 %) ma dwie pozycje: samochód osobowy należy do pozycji „pozostałe”, czyli
    do wyższej stawki. Bez kategorii program nie wie, której pozycji składnik należy, więc obniżka
    musi być niższa od obu (niższa stawka). Nie zgaduje."""
    kandydaci = _stawki_symbolu(kst, na_dzien)
    if len(kandydaci) == 1:
        return next(iter(kandydaci))
    return max(kandydaci) if samochod_osobowy else min(kandydaci)


def stawka_do_zmiany_na_rok(kst: str, stawka_skladnika: Decimal, na_dzien: date) -> Decimal:
    """Stawka Wykazu, od której liczy się zmiana stawki na rok (art. 22i ust. 9 PIT).

    Dla symbolu bez wiersza węższego to `stawka_z_wykazu`, a gdy ma dwie stawki, stawka
    składnika, jeśli jest jedną z nich. Dla wiersza węższego niż rodzaj
    (kioski w 103) stawki wiersza nie wolno podać całemu rodzajowi, ale składnik ma stawkę
    zapisaną przy wprowadzeniu: zmiana liczy się od niej, o ile jest jedną z dwóch stawek
    Wykazu dla tego symbolu (wąskiej albo ogólnej). Inna stawka to odmowa; program nie
    zamienia jej na żadną z tych dwóch."""
    pasujace = _pasujace_wiersze(kst, na_dzien)
    najdluzszy = max(len(w.symbol_kst) for w in pasujace)
    symbol = symbol_wykazu(kst)
    najlepsze = {w.stawka for w in pasujace if len(w.symbol_kst) == najdluzszy}
    wezsze = [
        w for w in pasujace if len(w.symbol_kst) == najdluzszy and _zwezony(w, symbol)
    ]
    if not wezsze:
        # Symbol bez wiersza węższego z dwiema stawkami (745, 511), których pozycje razem
        # pokrywają rodzaj: punktem zmiany jest stawka składnika, jeśli jest jedną z nich.
        # Inna odmawia tak jak przy przyjęciu.
        if stawka_skladnika in najlepsze:
            return stawka_skladnika
        return stawka_z_wykazu(kst, na_dzien)
    dopuszczalne = {w.stawka for w in wezsze}
    ogolne = _reszta(symbol, pasujace)
    if ogolne:
        najdluzszy_ogolny = max(len(w.symbol_kst) for w in ogolne)
        dopuszczalne |= {w.stawka for w in ogolne if len(w.symbol_kst) == najdluzszy_ogolny}
    if stawka_skladnika not in dopuszczalne:
        opcje = ", ".join(_procent(s) for s in sorted(dopuszczalne))
        raise KpirError(
            f"Symbol KŚT {kst!r} ma w Wykazie wiersz węższy niż rodzaj. Stawka składnika "
            f"({_procent(stawka_skladnika)}) nie jest żadną ze stawek Wykazu dla tego symbolu "
            f"({opcje}), więc zmiana na rok nie ma punktu odniesienia. Program nie wybiera "
            "punktu za podatnika.",
            kod="kpir.kst_wezszy_wyjatek",
        )
    return stawka_skladnika


def _procent(stawka: Decimal) -> str:
    return f"{(stawka * 100).normalize():f} %"


def _komunikat_wezszego_wyjatku(
    kst: str,
    wezsze: list[rejestr_regul.WierszWykazu],
    pasujace: list[rejestr_regul.WierszWykazu],
) -> str:
    """Odmowa z obiema stawkami i pełnymi nazwami: wiersz węższy i wiersz ogólny, który
    obejmowałby resztę rodzaju. Bez wiersza ogólnego program mówi to wprost."""
    opis_wezszych = "; ".join(f"{w.nazwa} ({_procent(w.stawka)})" for w in wezsze)
    symbol = symbol_wykazu(kst)
    ogolne = _reszta(symbol, pasujace)
    if ogolne:
        najdluzszy_ogolny = max(len(w.symbol_kst) for w in ogolne)
        opis_ogolnych = "; ".join(
            f"{w.nazwa} ({_procent(w.stawka)})"
            for w in ogolne
            if len(w.symbol_kst) == najdluzszy_ogolny
        )
        reszta = f"pozostałe składniki tego rodzaju: {opis_ogolnych}"
    else:
        reszta = "w Wykazie nie ma stawki dla całego rodzaju"
    return (
        f"Symbol KŚT {kst!r} ma w Wykazie wiersz węższy niż rodzaj: {opis_wezszych}. "
        f"Ta stawka nie należy do całego rodzaju, a {reszta}. "
        "Program nie wybiera, do którego wiersza należy składnik: podaj stawkę wprost."
    )

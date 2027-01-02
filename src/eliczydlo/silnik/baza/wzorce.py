"""Wyzwalacze tabeli z jej opisu: wzorce i reguły klas.

`wyzwalacze` zwraca tekst SQL, który migracja wkleja po `CREATE TABLE`. Nazwy to
`trg_<tabela>_<rola>`, a dla tabeli pozycji `trg_<pozycje>_<wstaw|zmiana|usun>`.
Kod przed `|` w `RAISE` czyta `bledy.jako_odmowa`.

Poza generatorem zostaje `korekta`: to pole i odczyt bez wyzwalacza. Reguła z kolumną,
której `kolumny` jeszcze nie mają, nie powstaje; powstaje po `ADD COLUMN`.
"""

from __future__ import annotations

import re

from eliczydlo.silnik.baza.klasy import Klasa, OpisTabeli, Pozycje, Relacja

_NAZWA = re.compile(r"[a-z][a-z0-9_]*")
# Element `klucze` to kolumna albo `ifnull(kolumna, stała)`, jak w indeksie `strata_rok`.
_IFNULL = re.compile(r"ifnull\(([a-z][a-z0-9_]*), (\d+)\)")
# Słowo kluczowe SQL w cudzysłowie, bo kontrakt nazywa kolumnę `"do"`.
_SLOWA_KLUCZOWE = frozenset({"do"})
_ZAMKNIECIE = "zamkniecie"
_CHRONIONE = frozenset(
    {Klasa.ZAPIS, Klasa.DOKUMENT, Klasa.DECYZJA, Klasa.OBLICZENIE, Klasa.DZIENNIK}
)
# Te klasy nie wolno usunąć nigdy. Dokument usuwa się tylko roboczy.
_USUWANE_ZAWSZE = frozenset(
    {Klasa.ZAPIS, Klasa.DECYZJA, Klasa.OBLICZENIE, Klasa.DZIENNIK, Klasa.OKNO, Klasa.KARTOTEKA}
)
_KOD_NIEZMIENNY = "baza.zapis_niezmienny"
_KOD_NIEUSUWALNY = "baza.zapis_nieusuwalny"
_KOD_OKNO = "baza.okno_naklada_sie"
_KOD_PODMIANA = "baza.podmiana"


def wyzwalacze(tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]) -> str:
    """Tekst wyzwalaczy tabeli. `kolumny` to aktualna lista kolumn, także po `ADD COLUMN`.

    Wyzwalacz klucza czynnego powstaje dopiero, gdy `kolumny` mają wszystkie kolumny klucza.
    """
    _sprawdz(tabela, opis, kolumny)
    gotowe = [
        *_dopinane(tabela, opis, kolumny),
        *_zmiana_i_usuniecie(tabela, opis, kolumny),
        *_wstaw(tabela, opis, kolumny),
        *_pozycje(tabela, opis, kolumny),
        *_storno(tabela, opis, kolumny),
        *_pusty(tabela, opis, kolumny),
        *_bilans(tabela, opis, kolumny),
        *_podmiana(tabela, opis, kolumny),
        *_cofa(tabela, opis, kolumny),
        *_zamkniety(tabela, opis, kolumny),
        *_czynny(tabela, opis, kolumny),
        *_okno(tabela, opis, kolumny),
    ]
    for wlasny in opis.wlasne:
        if any(nazwa == wlasny for nazwa, _ in gotowe):
            raise ValueError(f"Nazwa własnego wyzwalacza {wlasny} jest zajęta przez wzorzec.")
    return "\n".join(sql for _, sql in gotowe)


def _sprawdz(tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]) -> None:
    nazwy = [tabela, *kolumny, *opis.dopinane, *opis.klucz_okna, *opis.klucz_czynny]
    nazwy += [*opis.ksiegi, *opis.wlasne]
    nazwy += [kolumna for klucz in opis.klucze for kolumna, _ in klucz.gdy]
    if opis.klucz_gdy is not None:
        nazwy.append(opis.klucz_gdy)
    if opis.data_okresu is not None:
        nazwy.append(opis.data_okresu)
    for pozycje in opis.pozycje:
        nazwy += [pozycje.tabela, pozycje.klucz, *pozycje.grupa_storna]
    for nazwa in nazwy:
        if not _NAZWA.fullmatch(nazwa):
            raise ValueError(f"Nieprawidłowa nazwa w SQL: {nazwa!r}.")
    if opis.bilans and (len(opis.pozycje) != 1 or "zatwierdzono" not in kolumny):
        raise ValueError(f"Tabela {tabela}: bilans wymaga jednej tabeli pozycji i zatwierdzono.")
    if opis.puste_gdy is not None and not opis.pozycje:
        raise ValueError(f"Tabela {tabela}: puste_gdy wymaga pozycji.")
    if opis.korekta is not None and opis.klasa is not Klasa.DOKUMENT:
        raise ValueError(f"Tabela {tabela}: korekta dotyczy tylko DOKUMENT.")
    if opis.pozycje and opis.klasa not in _CHRONIONE:
        raise ValueError(f"Tabela {tabela}: klasa {opis.klasa} nie ma pozycji.")
    if opis.klucz_gdy is not None and not opis.klucz_czynny:
        raise ValueError(f"Tabela {tabela}: klucz_gdy bez klucz_czynny.")
    if opis.klucz_okna and opis.klasa is not Klasa.OKNO:
        raise ValueError(f"Tabela {tabela}: klucz_okna dotyczy tylko klasy OKNO.")
    if opis.klasa is Klasa.OKNO and ("od" not in kolumny or "do" not in kolumny):
        raise ValueError(f"Tabela {tabela}: okno wymaga kolumn od i do.")
    if opis.ksiegi and opis.data_okresu is None:
        raise ValueError(f"Tabela {tabela}: ksiegi bez data_okresu.")
    if opis.data_okresu is not None and not opis.ksiegi:
        raise ValueError(f"Tabela {tabela}: data_okresu bez ksiegi.")
    if opis.klasa is Klasa.DOKUMENT and "zatwierdzono" not in kolumny:
        raise ValueError(f"Tabela {tabela}: dokument wymaga kolumny zatwierdzono.")
    if opis.pozycje and opis.klasa is Klasa.ZAPIS and "zatwierdzono" not in kolumny:
        raise ValueError(f"Tabela {tabela}: zapis z pozycjami wymaga kolumny zatwierdzono.")


def _kol(kolumna: str) -> str:
    return f'"{kolumna}"' if kolumna in _SLOWA_KLUCZOWE else kolumna


def _wyzwalacz(
    nazwa: str,
    kiedy: str,
    tabela: str,
    warunek: str | None,
    kod: str,
    zdanie: str,
) -> tuple[str, str]:
    gdy = f"\nWHEN {warunek}" if warunek is not None else ""
    sql = (
        f"CREATE TRIGGER {nazwa} {kiedy} ON {tabela}{gdy}\n"
        f"BEGIN SELECT RAISE(ABORT, '{kod}|{zdanie}'); END;"
    )
    return nazwa, sql


def _dopinane(
    tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]
) -> list[tuple[str, str]]:
    # Wartość z NULL wolno wpisać, a potem już nie zmieniać. Kolumna spoza `kolumny`
    # dostaje wyzwalacz po `ADD COLUMN`, bo SQLite odrzuca `UPDATE OF` na brakującej kolumnie.
    return [
        _wyzwalacz(
            f"trg_{tabela}_dopinane_{kolumna}",
            f"BEFORE UPDATE OF {_kol(kolumna)}",
            tabela,
            f"OLD.{_kol(kolumna)} IS NOT NULL AND NEW.{_kol(kolumna)} IS NOT OLD.{_kol(kolumna)}",
            _KOD_NIEZMIENNY,
            "Wartość wpisana raz nie zmienia się.",
        )
        for kolumna in opis.dopinane
        if kolumna in kolumny
    ]


def _zmiana_i_usuniecie(
    tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]
) -> list[tuple[str, str]]:
    if opis.usuwa_robocze and opis.klasa is not Klasa.ZAPIS:
        raise ValueError(f"Tabela {tabela}: usuwa_robocze dotyczy tylko zapisu.")
    if opis.usuwa_gdy_roboczy is not None and opis.klasa is not Klasa.DZIENNIK:
        raise ValueError(f"Tabela {tabela}: usuwa_gdy_roboczy dotyczy tylko dziennika nagłówka.")
    wynik: list[tuple[str, str]] = []
    if opis.klasa in _CHRONIONE:
        zmiana = _zmiana(tabela, opis, kolumny)
        if zmiana is not None:
            wynik.append(zmiana)
    if opis.usuwa_gdy_roboczy is not None:
        naglowek, kolumna = opis.usuwa_gdy_roboczy
        # Wiersz znika tylko przy roboczym nagłówku, a przy zatwierdzonym baza odrzuca usunięcie.
        wynik.append(
            _wyzwalacz(
                f"trg_{tabela}_usun",
                "BEFORE DELETE",
                tabela,
                f"EXISTS (SELECT 1 FROM {naglowek} h WHERE h.id = OLD.{kolumna} AND h.zatwierdzono IS NOT NULL)",
                _KOD_NIEUSUWALNY,
                "Zatwierdzonego wpisu nie usuwa się. Popraw go storno.",
            )
        )
    elif opis.klasa in _USUWANE_ZAWSZE and not opis.usuwa_robocze:
        wynik.append(
            _wyzwalacz(
                f"trg_{tabela}_usun",
                "BEFORE DELETE",
                tabela,
                None,
                _KOD_NIEUSUWALNY,
                "Tego wpisu nie usuwa się.",
            )
        )
    elif opis.klasa is Klasa.DOKUMENT or opis.usuwa_robocze:
        wynik.append(
            _wyzwalacz(
                f"trg_{tabela}_usun",
                "BEFORE DELETE",
                tabela,
                "OLD.zatwierdzono IS NOT NULL",
                _KOD_NIEUSUWALNY,
                (
                    "Zatwierdzonego dokumentu nie usuwa się. Wystaw korektę."
                    if opis.klasa is Klasa.DOKUMENT
                    else "Zatwierdzonego wpisu nie usuwa się. Popraw go storno."
                ),
            )
        )
    return wynik


def _zmiana(
    tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]
) -> tuple[str, str] | None:
    # Zatwierdzenie zapisuje `lp` i `zatwierdzono` razem, więc przed nim wiersz wolno zmienić.
    zatwierdzenie = "zatwierdzono" in kolumny
    chronione = [
        kolumna
        for kolumna in kolumny
        if kolumna not in opis.dopinane and kolumna != "zatwierdzono"
    ]
    zmiany = [f"NEW.{_kol(kolumna)} IS NOT OLD.{_kol(kolumna)}" for kolumna in chronione]
    if not zatwierdzenie:
        if not zmiany:
            return None
        return _wyzwalacz(
            f"trg_{tabela}_zmiana",
            "BEFORE UPDATE",
            tabela,
            " OR ".join(zmiany),
            _KOD_NIEZMIENNY,
            "Tego wpisu nie zmienia się. Dopisz nowy wpis.",
        )
    zmiany.append("NEW.zatwierdzono IS NOT OLD.zatwierdzono")
    if opis.klasa is Klasa.DOKUMENT:
        zdanie = "Zatwierdzonego dokumentu nie zmienia się. Wystaw korektę."
    else:
        zdanie = "Zatwierdzonego zapisu nie zmienia się. Popraw go storno."
    return _wyzwalacz(
        f"trg_{tabela}_zmiana",
        "BEFORE UPDATE",
        tabela,
        f"OLD.zatwierdzono IS NOT NULL AND ({' OR '.join(zmiany)})",
        _KOD_NIEZMIENNY,
        zdanie,
    )


def _wstaw(tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]) -> list[tuple[str, str]]:
    # Zapis z pozycjami i dokument powstają roboczy. Zatwierdza się je osobno, po pozycjach.
    if "zatwierdzono" not in kolumny or opis.klasa not in (Klasa.ZAPIS, Klasa.DOKUMENT):
        return []
    return [
        _wyzwalacz(
            f"trg_{tabela}_wstaw",
            "BEFORE INSERT",
            tabela,
            "NEW.zatwierdzono IS NOT NULL",
            "baza.wstaw_roboczy",
            "Nowy zapis powstaje roboczy. Zatwierdza się go osobno.",
        )
    ]


def _nagłowek_zatwierdzony(tabela: str, klucz: str, strona: str) -> str:
    return (
        f"EXISTS (SELECT 1 FROM {tabela} h WHERE h.id = {strona}.{_kol(klucz)} "
        "AND h.zatwierdzono IS NOT NULL)"
    )


def _pozycje(
    tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]
) -> list[tuple[str, str]]:
    # Pozycje nagłówka z zatwierdzeniem blokuje się od zatwierdzenia. Bez zatwierdzenia
    # (DECYZJA i pozostałe) blokuje się zmianę i usunięcie od wstawienia.
    wynik: list[tuple[str, str]] = []
    zatwierdzenie = "zatwierdzono" in kolumny
    for pozycje in opis.pozycje:
        if zatwierdzenie:
            zdanie = "Składnika zatwierdzonego zapisu nie zmienia się."
            wstaw = _nagłowek_zatwierdzony(tabela, pozycje.klucz, "NEW")
            zmien = (
                f"{_nagłowek_zatwierdzony(tabela, pozycje.klucz, 'OLD')} OR "
                f"{_nagłowek_zatwierdzony(tabela, pozycje.klucz, 'NEW')}"
            )
            usun = _nagłowek_zatwierdzony(tabela, pozycje.klucz, "OLD")
            wynik.append(
                _wyzwalacz(
                    f"trg_{pozycje.tabela}_wstaw",
                    "BEFORE INSERT",
                    pozycje.tabela,
                    wstaw,
                    _KOD_NIEZMIENNY,
                    zdanie,
                )
            )
            wynik.append(
                _wyzwalacz(
                    f"trg_{pozycje.tabela}_zmiana",
                    "BEFORE UPDATE",
                    pozycje.tabela,
                    zmien,
                    _KOD_NIEZMIENNY,
                    zdanie,
                )
            )
            wynik.append(
                _wyzwalacz(
                    f"trg_{pozycje.tabela}_usun",
                    "BEFORE DELETE",
                    pozycje.tabela,
                    usun,
                    _KOD_NIEZMIENNY,
                    zdanie,
                )
            )
        else:
            zdanie = "Składnika tej listy nie zmienia się po wstawieniu."
            wynik.append(
                _wyzwalacz(
                    f"trg_{pozycje.tabela}_zmiana",
                    "BEFORE UPDATE",
                    pozycje.tabela,
                    None,
                    _KOD_NIEZMIENNY,
                    zdanie,
                )
            )
            wynik.append(
                _wyzwalacz(
                    f"trg_{pozycje.tabela}_usun",
                    "BEFORE DELETE",
                    pozycje.tabela,
                    None,
                    _KOD_NIEZMIENNY,
                    zdanie,
                )
            )
    return wynik


def _storno(
    tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]
) -> list[tuple[str, str]]:
    # Storno istnieje tylko w ZAPIS. DOKUMENT poprawia się korektą, a nie storno.
    if opis.klasa is not Klasa.ZAPIS:
        return []
    for kolumna in ("rodzaj_zapisu", "koryguje_id"):
        if kolumna not in kolumny:
            raise ValueError(f"Tabela {tabela}: zapis wymaga kolumny {kolumna}.")
    if opis.pozycje:
        sumy = [suma for pozycje in opis.pozycje if (suma := _suma_storna(pozycje)) is not None]
        odwrocenie = (
            f"  NOT EXISTS (SELECT 1 FROM {tabela} o WHERE o.id = NEW.koryguje_id"
            " AND o.zatwierdzono IS NOT NULL AND o.rodzaj_zapisu <> 'storno')"
        )
        # Bez pozycji z kwotą nie ma sumy do sprawdzenia, zostaje samo odwrócenie zapisu.
        warunki = [odwrocenie]
        if sumy:
            warunki.append(f"  OR {' OR '.join(sumy)}")
        warunek = (
            "NEW.zatwierdzono IS NOT NULL AND NEW.rodzaj_zapisu = 'storno' AND (\n"
            + "\n".join(warunki)
            + ")"
        )
        return [
            _wyzwalacz(
                f"trg_{tabela}_storno",
                "BEFORE UPDATE OF zatwierdzono",
                tabela,
                warunek,
                "baza.storno_niezgodne",
                "Storno nie znosi zatwierdzonego zapisu do zera.",
            )
        ]
    kwoty = [k for k in kolumny if k.endswith("_gr") and not k.startswith("w_tym_")]
    kwoty_wal = [k for k in kolumny if k.endswith("_wal")]
    if not kwoty and not kwoty_wal:
        raise ValueError(f"Tabela {tabela}: zapis bez pozycji wymaga kwoty w groszach albo w walucie.")
    if kwoty:
        zgodne = " AND ".join(f"NEW.{k} IS -o.{k}" for k in kwoty)
    else:
        # Kwota w walucie jest tekstem, więc przeciwna to ten sam tekst z minusem albo bez minusa.
        # Zero zostaje zerem, bo jego przeciwna bez minusa to ten sam napis. Znaki z trim to cyfry i kropka.
        zgodne = " AND ".join(
            f"NEW.{k} IS (CASE WHEN trim(o.{k}, '-0.') = '' THEN o.{k} "
            f"WHEN o.{k} LIKE '-%' THEN substr(o.{k}, 2) ELSE '-' || o.{k} END)"
            for k in kwoty_wal
        )
    warunek = (
        "NEW.rodzaj_zapisu = 'storno' AND NOT EXISTS (SELECT 1 FROM "
        f"{tabela} o WHERE o.id = NEW.koryguje_id AND o.rodzaj_zapisu <> 'storno' AND {zgodne})"
    )
    return [
        _wyzwalacz(
            f"trg_{tabela}_storno",
            "BEFORE INSERT",
            tabela,
            warunek,
            "baza.storno_niezgodne",
            "Storno nie znosi zapisu do zera.",
        )
    ]


def _suma_storna(pozycje: Pozycje) -> str | None:
    if not pozycje.kwota:
        return None
    where = f"{pozycje.klucz} IN (NEW.id, NEW.koryguje_id)"
    if pozycje.grupa_storna:
        grupa = ", ".join(pozycje.grupa_storna)
        return (
            f"EXISTS (SELECT 1 FROM {pozycje.tabela} WHERE {where} "
            f"GROUP BY {grupa} HAVING SUM(kwota_gr) <> 0)"
        )
    # Bez grupowania HAVING bez GROUP BY wymaga SQLite 3.39, a najniższa wersja to 3.37.
    return (
        f"EXISTS (SELECT 1 FROM (SELECT SUM(kwota_gr) AS suma FROM {pozycje.tabela} "
        f"WHERE {where}) WHERE suma <> 0)"
    )


def _pusty(
    tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]
) -> list[tuple[str, str]]:
    # Zatwierdzenie zapisu bez pozycji wymaga, by ta kolumna miała wartość.
    if not opis.pozycje or "zatwierdzono" not in kolumny:
        return []
    if opis.puste_gdy is not None and opis.puste_gdy not in kolumny:
        return []
    warunki = ["NEW.zatwierdzono IS NOT NULL"]
    if opis.puste_gdy is not None:
        warunki.append(f"NEW.{_kol(opis.puste_gdy)} IS NULL")
    for pozycje in opis.pozycje:
        warunki.append(
            f"NOT EXISTS (SELECT 1 FROM {pozycje.tabela} x "
            f"WHERE x.{_kol(pozycje.klucz)} = NEW.id)"
        )
    return [
        _wyzwalacz(
            f"trg_{tabela}_pusty",
            "BEFORE UPDATE OF zatwierdzono",
            tabela,
            " AND ".join(warunki),
            "baza.zapis_pusty",
            "Zapisu bez pozycji nie zatwierdza się.",
        )
    ]


def _bilans(
    tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]
) -> list[tuple[str, str]]:
    # Pozycje mają kolumny `kolumna` (WN albo MA) i `kwota_gr`. `_sprawdz` dopuszcza jedną tabelę.
    if not opis.bilans:
        return []
    pozycje = opis.pozycje[0]
    suma = (
        "(SELECT COALESCE(SUM(CASE WHEN kolumna = 'WN' THEN kwota_gr "
        "WHEN kolumna = 'MA' THEN -kwota_gr END), 0) "
        f"FROM {pozycje.tabela} WHERE {pozycje.klucz} = NEW.id)"
    )
    return [
        _wyzwalacz(
            f"trg_{tabela}_bilans",
            "BEFORE UPDATE OF zatwierdzono",
            tabela,
            f"NEW.zatwierdzono IS NOT NULL AND {suma} <> 0",
            "baza.bilans",
            "Suma WN różni się od MA.",
        )
    ]


def _chroniony(opis: OpisTabeli, kolumny: tuple[str, ...]) -> str | None:
    # Wiersz z zatwierdzeniem chroni się od zatwierdzenia. Bez niego chroni się od wstawienia.
    if opis.klasa in (Klasa.ZAPIS, Klasa.DOKUMENT) and "zatwierdzono" in kolumny:
        return "p.zatwierdzono IS NOT NULL"
    return None


def _zrodlo(element: str, alias: str) -> str:
    if (m := _IFNULL.fullmatch(element)) is not None:
        return f"ifnull({alias}.{m.group(1)}, {m.group(2)})"
    if _NAZWA.fullmatch(element) is None:
        raise ValueError(f"Nieprawidłowy element klucza: {element!r}.")
    return f"{alias}.{_kol(element)}"


def _gdy(warunek: tuple[str, Relacja], alias: str) -> str:
    kolumna, relacja = warunek
    return f"{alias}.{_kol(kolumna)} {relacja}"


def _konflikt(
    tabela: str, opis: OpisTabeli, nowy: str, stary: str | None, chroniony: str | None
) -> str:
    # `OR REPLACE` usuwa wiersz z tym samym id albo kluczem, więc szuka go przed zapisem.
    # Częściowy indeks nie obejmuje wierszy spoza swojego warunku, więc istniejący wiersz
    # i NEW muszą ten warunek spełniać, inaczej odrzucałby zwykłe ponowne próby.
    dopasowanie = [f"p.id = {nowy}.id"]
    for klucz in opis.klucze:
        pary = [f"{_zrodlo(k, 'p')} = {_zrodlo(k, nowy)}" for k in klucz.kolumny]
        pary += [_gdy(w, "p") for w in klucz.gdy]
        pary += [_gdy(w, nowy) for w in klucz.gdy]
        dopasowanie.append(f"({' AND '.join(pary)})")
    warunki = [f"({' OR '.join(dopasowanie)})"]
    if stary is not None:
        warunki.insert(0, f"p.id <> {stary}.id")
    if chroniony is not None:
        warunki.append(chroniony)
    return f"EXISTS (SELECT 1 FROM {tabela} p WHERE {' AND '.join(warunki)})"


def _podmiana(
    tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]
) -> list[tuple[str, str]]:
    if opis.klasa not in _CHRONIONE:
        return []
    chroniony = _chroniony(opis, kolumny)
    zdanie = "Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis."
    return [
        _wyzwalacz(
            f"trg_{tabela}_podmiana_wstaw",
            "BEFORE INSERT",
            tabela,
            _konflikt(tabela, opis, "NEW", None, chroniony),
            _KOD_PODMIANA,
            zdanie,
        ),
        _wyzwalacz(
            f"trg_{tabela}_podmiana_zmiana",
            "BEFORE UPDATE",
            tabela,
            _konflikt(tabela, opis, "NEW", "OLD", chroniony),
            _KOD_PODMIANA,
            zdanie,
        ),
    ]


def _cofa(tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]) -> list[tuple[str, str]]:
    # Wiersz z `cofa_id` tylko cofa. Cofnięcia nie cofa się drugi raz.
    if "cofa_id" not in kolumny:
        return []
    return [
        _wyzwalacz(
            f"trg_{tabela}_cofa",
            "BEFORE INSERT",
            tabela,
            "NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM "
            f"{tabela} o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)",
            "baza.cofa_niezgodne",
            "Cofa się wpis, który sam jest cofnięciem.",
        )
    ]


def _zamkniety(
    tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]
) -> list[tuple[str, str]]:
    if not opis.ksiegi or opis.data_okresu is None or opis.data_okresu not in kolumny:
        return []
    ksiegi = ", ".join(f"'{ksiega}'" for ksiega in opis.ksiegi)
    data = _kol(opis.data_okresu)
    do = _kol("do")
    # Roboczy zapis z zatwierdzeniem wolno przygotować w zamkniętym okresie, więc blokuje
    # dopiero zatwierdzenie.
    if "zatwierdzono" in kolumny:
        kiedy = "BEFORE UPDATE OF zatwierdzono"
        poczatek = "NEW.zatwierdzono IS NOT NULL AND "
    else:
        kiedy = "BEFORE INSERT"
        poczatek = ""
    warunek = (
        f"{poczatek}EXISTS (SELECT 1 FROM {_ZAMKNIECIE} z WHERE z.ksiega IN ({ksiegi}) "
        "AND z.cofa_id IS NULL\n"
        f"    AND NEW.{data} BETWEEN z.od AND z.{do}\n"
        f"    AND NOT EXISTS (SELECT 1 FROM {_ZAMKNIECIE} c WHERE c.cofa_id = z.id))"
    )
    return [
        _wyzwalacz(
            f"trg_{tabela}_zamkniety",
            kiedy,
            tabela,
            warunek,
            "baza.okres_zamkniety",
            "Okres jest zamknięty.",
        )
    ]


def _czynny(
    tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]
) -> list[tuple[str, str]]:
    if not opis.klucz_czynny:
        return []
    if not all(k in kolumny for k in opis.klucz_czynny):
        return []
    if opis.klucz_gdy is not None and opis.klucz_gdy not in kolumny:
        return []
    gdy_nowy = "" if opis.klucz_gdy is None else f" AND NEW.{opis.klucz_gdy} IS NOT NULL"
    gdy_stary = "" if opis.klucz_gdy is None else f" AND s.{opis.klucz_gdy} IS NOT NULL"
    klucz = " AND ".join(f"s.{_kol(k)} IS NEW.{_kol(k)}" for k in opis.klucz_czynny)
    if opis.klasa is Klasa.ZAPIS:
        # Zapis nie ma `cofa_id`. Czynny jest wiersz, którego nie odwrócił storno, a sam storno
        # nie jest czynny.
        nowy = "NEW.rodzaj_zapisu <> 'storno'"
        stary = "s.rodzaj_zapisu <> 'storno'"
        odwrocony = (
            f"NOT EXISTS (SELECT 1 FROM {tabela} c "
            "WHERE c.koryguje_id = s.id AND c.rodzaj_zapisu = 'storno')"
        )
    else:
        if "cofa_id" not in kolumny:
            raise ValueError(f"Tabela {tabela}: klucz czynny wymaga kolumny cofa_id.")
        nowy = "NEW.cofa_id IS NULL"
        stary = "s.cofa_id IS NULL"
        odwrocony = f"NOT EXISTS (SELECT 1 FROM {tabela} c WHERE c.cofa_id = s.id)"
    warunek = (
        f"{nowy}{gdy_nowy} AND EXISTS (\n"
        f"    SELECT 1 FROM {tabela} s WHERE {klucz}{gdy_stary} AND {stary}\n"
        f"    AND {odwrocony})"
    )
    return [
        _wyzwalacz(
            f"trg_{tabela}_czynny",
            "BEFORE INSERT",
            tabela,
            warunek,
            "baza.jest_czynny",
            "Taki wpis już jest. Najpierw go cofnij.",
        )
    ]


def _okno(
    tabela: str, opis: OpisTabeli, kolumny: tuple[str, ...]
) -> list[tuple[str, str]]:
    if opis.klasa is not Klasa.OKNO:
        return []
    if not all(k in kolumny for k in opis.klucz_okna):
        return []
    do = _kol("do")
    nakladanie = (
        f"NEW.od <= COALESCE(p.{do}, '9999-12-31') "
        f"AND COALESCE(NEW.{do}, '9999-12-31') >= p.od"
    )
    klucz = "".join(f" AND p.{_kol(k)} IS NEW.{_kol(k)}" for k in opis.klucz_okna)
    zdanie = "Okno nachodzi na inne okno tego klucza."
    return [
        _wyzwalacz(
            f"trg_{tabela}_okno_wstaw",
            "BEFORE INSERT",
            tabela,
            f"EXISTS (SELECT 1 FROM {tabela} p WHERE {nakladanie}{klucz})",
            _KOD_OKNO,
            zdanie,
        ),
        _wyzwalacz(
            f"trg_{tabela}_okno_zmiana",
            "BEFORE UPDATE",
            tabela,
            f"EXISTS (SELECT 1 FROM {tabela} p WHERE p.id <> NEW.id AND {nakladanie}{klucz})",
            _KOD_OKNO,
            zdanie,
        ),
    ]

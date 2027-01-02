"""Przeniesienie rejestru złożeń i kopii zapasowych z modułu rdzen.

Oba stare tabele mają wartości zapisane tekstem, więc każda wartość jest sprawdzana ze słownikiem starego CHECK.
Wartość spoza słownika daje odmowę przeniesienia, a wiersz nie wchodzi do nowej bazy.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.kwoty import na_gr
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.moduly.rdzen_dziennik import ENCJE, Encja
from eliczydlo.przeniesienie.wartosci import wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA

# Słowniki z ostatniego CHECK starej tabeli (migracja 0081 dla zlozenie, 0026 dla kopia_zapasowa).
# Nowa tabela ma te same wartości, więc przechodzą bez zmiany. `rodzaj` złożenia jest wolnym tekstem w obu układach.
KANALY_ZLOZENIA: frozenset[str] = frozenset(("zus_dra", "edeklaracje", "ceidg", "jpk_v7k", "inny"))
STATUSY_ZLOZENIA: frozenset[str] = frozenset(("wyslane", "przyjete", "odrzucone"))
ZRODLA_ZLOZENIA: frozenset[str] = frozenset(("program", "recznie"))
RODZAJE_KOPII: frozenset[str] = frozenset(("zrzut", "integralnosc", "odtworzenie", "wysylka"))

_ODRZUCONO = "przeniesienie.zapis_odrzucony"


def zlozenia(z: Zrodlo, c: Cel) -> None:
    for w in z.wiersze("zlozenie"):
        zrodla = (Pochodzenie("zlozenie", str(w["id"])),)
        with wiersz_starej(c, "zlozenie", w["id"]):
            wiersz = _wiersz_zlozenia(w, zrodla, c)
            if wiersz is None:
                continue
            c.wstaw("zlozenie", wiersz, zrodla=zrodla, id=odczyt.calkowita_lub_brak("id", w["id"]))


def _chwila_zlozenia(tekst: str) -> str | None:
    # Stary program pisał czas warszawski bez strefy. Nowa baza trzyma chwilę w UTC z końcówką `Z`, a porównanie tekstu
    # w MIN i ORDER BY działa tylko przy jednej postaci. Czas bez strefy dostaje strefę warszawską.
    try:
        chwila = datetime.fromisoformat(tekst)
    except ValueError:
        return None
    if chwila.utcoffset() is None:
        chwila = chwila.replace(tzinfo=WARSZAWA)
    return chwila_utc(chwila)


def _wiersz_zlozenia(
    w: Mapping[str, int | float | str | bytes | None], zrodla: tuple[Pochodzenie, ...], c: Cel
) -> dict[str, SqlWartosc] | None:
    kanal = _dozwolona(c, zrodla, "kanal", odczyt.tekst(w["kanal"]), KANALY_ZLOZENIA)
    status = _dozwolona(c, zrodla, "status", odczyt.tekst(w["status"]), STATUSY_ZLOZENIA)
    zrodlo = _dozwolona(c, zrodla, "zrodlo", odczyt.tekst(w["zrodlo"]), ZRODLA_ZLOZENIA)
    rodzaj = odczyt.tekst(w["rodzaj"])
    zlozono = odczyt.tekst(w["zlozono"])
    if kanal is None or status is None or zrodlo is None:
        return None
    if rodzaj is None or zlozono is None:
        c.odmowa(_ODRZUCONO, zrodla, "Złożenie nie ma rodzaju albo czasu złożenia.", "Uzupełnij złożenie w starym programie.")
        return None
    chwila = _chwila_zlozenia(zlozono)
    if chwila is None:
        c.odmowa(
            _ODRZUCONO,
            zrodla,
            "Złożenie ma czas, którego program nie odczyta.",
            "Popraw czas złożenia w starym programie.",
        )
        return None
    try:
        kwota_gr = na_gr(odczyt.tekst(w["kwota"]))
    except Odmowa as odmowa:
        c.odmowa(odmowa.kod, zrodla, odmowa.komunikat, odmowa.co_dalej)
        return None
    wiersz: dict[str, SqlWartosc] = {
        "kanal": kanal,
        "rodzaj": rodzaj,
        "okres": odczyt.tekst(w["okres"]),
        "identyfikator": odczyt.tekst(w["identyfikator"]),
        "numer_dokumentu": odczyt.numer_1_99("numer_dokumentu", w["numer_dokumentu"]),
        "kwota_gr": kwota_gr,
        "zlozono": chwila,
        "status": status,
        "zrodlo": zrodlo,
        "sciezka_potwierdzenia": odczyt.tekst(w["sciezka_potwierdzenia"]),
        "sha256_pliku": odczyt.tekst(w["sha256_pliku"]),
        "uwagi": odczyt.tekst(w["uwagi"]),
    }
    utworzono = odczyt.tekst(w["utworzono"])
    if utworzono is not None:
        wiersz["utworzono"] = utworzono
    return wiersz


def kopie(z: Zrodlo, c: Cel) -> None:
    for w in z.wiersze("kopia_zapasowa"):
        with wiersz_starej(c, "kopia_zapasowa", w["id"]):
            zrodla = (Pochodzenie("kopia_zapasowa", str(w["id"])),)
            rodzaj = _dozwolona(c, zrodla, "rodzaj", odczyt.tekst(w["rodzaj"]), RODZAJE_KOPII)
            udane = odczyt.calkowita_lub_brak("udane", w["udane"])
            wykonano = odczyt.tekst(w["wykonano_ts"])
            if rodzaj is None:
                continue
            if udane not in (0, 1) or wykonano is None:
                c.odmowa(
                    _ODRZUCONO,
                    zrodla,
                    "Kopia nie ma znacznika udane równego 0 albo 1 albo czasu wykonania.",
                    "Popraw wpis kopii w starym programie.",
                )
                continue
            wiersz: dict[str, SqlWartosc] = {
                "rodzaj": rodzaj,
                "udane": udane,
                "nazwa_pliku": odczyt.tekst(w["nazwa_pliku"]),
                "sha256": odczyt.tekst(w["sha256"]),
                "rozmiar": odczyt.calkowita_lub_brak("rozmiar_bajtow", w["rozmiar_bajtow"]),
                "lokalizacja": odczyt.tekst(w["lokalizacja"]),
                "szczegoly": odczyt.tekst(w["szczegoly"]),
                "wykonano": wykonano,
            }
            c.wstaw("kopia_zapasowa", wiersz, zrodla=zrodla, id=odczyt.calkowita_lub_brak("id", w["id"]))


# Rozszerzenie mówi typ treści. Nieznane rozszerzenie nie zgaduje typu, tylko dostaje typ ogólny.
TYPY_PO_ROZSZERZENIU: Mapping[str, str] = {
    ".pdf": "application/pdf",
    ".xml": "application/xml",
    ".json": "application/json",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
TYP_NIEZNANY = "application/octet-stream"
RODZAJE_DOKUMENTU: frozenset[str] = frozenset(("faktura_sprzedazy", "faktura_zakupu", "wyciag_bankowy", "upo", "inny"))
ZRODLA_DOKUMENTU: frozenset[str] = frozenset(("ksef", "wystawienie", "recznie", "import"))
ROZSTRZYGNIECIA: frozenset[str] = frozenset(("duplikat", "nie_duplikat"))
# Stan zadania starej kolejki i jego odpowiednik w wykonanie_operacji. Zadanie `oczekuje` nie skończyło się w starym programie.
STANY_KOLEJKI: Mapping[str, str] = {"zakonczone": "wykonane", "blad": "blad", "w_toku": "niepewne", "oczekuje": "odmowa"}
_WISZACE = "przeniesienie.wiszace_wskazanie"
_NIESKONCZONE = "przeniesienie.zadanie_nieskonczone"
OSOBA_HISTORYCZNA = "przeniesienie"


def dokumenty(z: Zrodlo, c: Cel) -> None:
    for w in sorted(z.wiersze("dokument"), key=_id_wiersza):
        with wiersz_starej(c, "dokument", w["id"]):
            _dokument(w, c)


def _dokument(w: Mapping[str, int | float | str | bytes | None], c: Cel) -> None:
    nr = odczyt.calkowita_lub_brak("id", w["id"])
    if nr is None:
        raise ValueError("Dokument bez id.")
    zrodla = (Pochodzenie("dokument", str(nr)),)
    rodzaj = _dozwolona(c, zrodla, "rodzaj", odczyt.tekst(w["rodzaj"]), RODZAJE_DOKUMENTU)
    zrodlo = _dozwolona(c, zrodla, "zrodlo", odczyt.tekst(w["zrodlo"]), ZRODLA_DOKUMENTU)
    if rodzaj is None or zrodlo is None:
        return
    sciezka = odczyt.tekst(w["sciezka"]) or None
    sha_stary = odczyt.tekst(w["hash_sha256"]) or None
    wersja = odczyt.calkowita_lub_brak("wersja", w["wersja"])
    if (sciezka is None and sha_stary is None) or wersja is None:
        c.odmowa(
            _ODRZUCONO,
            zrodla,
            "Dokument nie ma treści (ścieżki albo sumy SHA-256) ani numeru wersji.",
            "Popraw dokument w starym programie.",
        )
        return
    sha: str | None = None
    if sha_stary is not None:
        try:
            sha = skrot_hex(sha_stary)
        except ValueError:
            c.odmowa(
                _ODRZUCONO,
                zrodla,
                f"Pole hash_sha256 dokumentu nie jest skrótem SHA-256 w base64: „{sha_stary}”.",
                "Popraw skrót dokumentu w starym programie.",
            )
            return
    try:
        kwota = _kwota_brutto(w["kwota_brutto"])
    except Odmowa as odmowa:
        c.odmowa(odmowa.kod, zrodla, odmowa.komunikat, odmowa.co_dalej)
        return
    poprzednia_stara = odczyt.calkowita_lub_brak("poprzednia_wersja_id", w["poprzednia_wersja_id"])
    poprzednia = None
    if poprzednia_stara is not None:
        poprzednia = c.nowe_id(Pochodzenie("dokument", str(poprzednia_stara)), "dokument")
        if poprzednia is None:
            c.odmowa(
                _WISZACE,
                zrodla,
                "Poprzednia wersja dokumentu nie ma wiersza w nowej bazie.",
                "Sprawdź wersje dokumentu w starym programie.",
            )
            return
    wskazanie = _wskazanie_dokumentu(w, zrodla, c)
    if wskazanie is None:
        return
    plik_id = _plik_dokumentu(w, nr, zrodla, c, sciezka, sha)
    if plik_id is None:
        return
    wiersz: dict[str, SqlWartosc] = {
        "rodzaj": rodzaj,
        "plik_id": plik_id,
        "numer_dokumentu": odczyt.tekst(w["numer_dokumentu"]),
        "nr_ksef": odczyt.tekst(w["nr_ksef"]),
        "kontrahent_nip": odczyt.tekst(w["kontrahent_nip"]),
        "data_dokumentu": odczyt.tekst(w["data_dokumentu"]),
        "kwota_brutto_gr": kwota,
        "zrodlo": zrodlo,
        "wersja": wersja,
        "poprzednia_wersja_id": poprzednia,
        "tabela": wskazanie[0],
        "wiersz_id": wskazanie[1],
    }
    utworzono = odczyt.tekst(w["dodano_ts"])
    if utworzono is not None:
        wiersz["utworzono"] = utworzono
    c.wstaw("dokument", wiersz, zrodla=zrodla, id=nr)


# Typ powiązania dokumentu z pozycją wyciągu. Stary program zapisuje go w `dokument.encja_typ`, a w dzienniku
# zapisuje pozycję jako `wyciag_pozycja`, więc ten typ nie jest encją dziennika i nie ma wiersza w encje_dziennika.tsv.
ENCJE_DOKUMENTU: Mapping[str, Encja] = {
    "wyciag_bankowy": Encja(stara_tabela="wyciag_pozycja", nowa_tabela="wyciag_pozycja", powod=""),
}


def _wskazanie_dokumentu(
    w: Mapping[str, int | float | str | bytes | None], zrodla: tuple[Pochodzenie, ...], c: Cel
) -> tuple[str | None, int | None] | None:
    """Tabela i nowy numer wiersza, do którego należy dokument. `None` oznacza odmowę, a dokument nie wchodzi."""
    encja = odczyt.tekst(w["encja_typ"])
    wskazany = odczyt.calkowita_lub_brak("encja_id", w["encja_id"])
    if encja is None and wskazany is None:
        return (None, None)
    if encja is None or wskazany is None:
        c.odmowa(
            _ODRZUCONO,
            zrodla,
            "Wskazanie dokumentu ma tylko jedną część: typ albo numer wiersza.",
            "Popraw dokument w starym programie.",
        )
        return None
    ent = ENCJE_DOKUMENTU.get(encja) or ENCJE.get(encja)
    if ent is None:
        c.odmowa(
            "przeniesienie.nieznana_encja",
            zrodla,
            f"Program nie zna encji „{encja}” dokumentu.",
            "Dopisz encję do encje_dziennika.tsv albo popraw dokument w starym programie.",
        )
        return None
    if not ent.ma_cel:
        c.odmowa(
            _ODRZUCONO,
            zrodla,
            f"Encja „{encja}” nie ma tabeli w nowej bazie, a dokument na nią wskazuje.",
            "Popraw dokument w starym programie.",
        )
        return None
    nowe = c.nowe_id(Pochodzenie(ent.stara_tabela, str(wskazany)), ent.nowa_tabela)
    if nowe is None:
        c.odmowa(
            _WISZACE,
            zrodla,
            f"Dokument wskazuje wiersz tabeli {ent.nowa_tabela}, którego nie ma w nowej bazie.",
            "Sprawdź, czy moduł tej tabeli został przeniesiony przed dokumentami.",
        )
        return None
    return (ent.nowa_tabela, nowe)


def _plik_dokumentu(
    w: Mapping[str, int | float | str | bytes | None],
    nr: int,
    zrodla: tuple[Pochodzenie, ...],
    c: Cel,
    sciezka: str | None,
    sha: str | None,
) -> int | None:
    """Numer wiersza `plik` dla dokumentu. Ta sama treść wskazuje istniejący wiersz, a nie drugi.

    Dwa dokumenty na jeden plik to odmowa z oboma numerami, bo tabela dokumentów wiąże plik jeden do jednego."""
    if sha is not None:
        istniejacy = c.wiersz_po_wartosci("plik", "sha256", sha)
        if istniejacy is not None:
            inny = c.wiersz_po_wartosci("dokument", "plik_id", istniejacy)
            if inny is not None:
                c.odmowa(
                    _ODRZUCONO,
                    zrodla,
                    f"Dokumenty {inny} i {nr} wskazują ten sam plik.",
                    "Usuń duplikat w starym programie albo rozstrzygnij go przed przeniesieniem.",
                )
                return None
            return istniejacy
    utworzono = odczyt.tekst(w["dodano_ts"])
    plik: dict[str, SqlWartosc] = {
        "klucz": hashlib.sha256(f"dokument:{nr}".encode("utf-8")).hexdigest()[:32],
        "nazwa": Path(sciezka).name if sciezka is not None else f"dokument-{nr}",
        "typ_mime": _typ_mime(sciezka),
        "sciezka": sciezka,
        "sha256": sha,
        "rozmiar": odczyt.calkowita_lub_brak("rozmiar_bajtow", w["rozmiar_bajtow"]),
    }
    if utworzono is not None:
        plik["utworzono"] = utworzono
    return c.wstaw("plik", plik, zrodla=zrodla)


def skrot_hex(skrot_base64: str) -> str:
    """Skrót ze starej bazy (base64 z surowego SHA-256, jak podaje go KSeF) w zapisie szesnastkowym, jak w `plik.sha256`.

    Zły zapis albo długość inna niż 32 bajty to `ValueError`, bo wtedy nie wiadomo, który plik to jest."""
    bajty = base64.b64decode(skrot_base64, validate=True)
    if len(bajty) != 32:
        raise ValueError(f"skrót ma {len(bajty)} bajtów zamiast 32")
    return bajty.hex()


def _typ_mime(sciezka: str | None) -> str:
    if sciezka is None:
        return TYP_NIEZNANY
    return TYPY_PO_ROZSZERZENIU.get(Path(sciezka).suffix.lower(), TYP_NIEZNANY)


def rozstrzygniecia(z: Zrodlo, c: Cel) -> None:
    for w in sorted(z.wiersze("rozstrzygniecie_duplikatu"), key=_id_wiersza):
        with wiersz_starej(c, "rozstrzygniecie_duplikatu", w["id"]):
            _rozstrzygniecie(w, c)


def _rozstrzygniecie(w: Mapping[str, int | float | str | bytes | None], c: Cel) -> None:
    nr = odczyt.calkowita_lub_brak("id", w["id"])
    if nr is None:
        raise ValueError("Rozstrzygnięcie bez id.")
    zrodla = (Pochodzenie("rozstrzygniecie_duplikatu", str(nr)),)
    stara_a = odczyt.calkowita_lub_brak("dokument_a_id", w["dokument_a_id"])
    stara_b = odczyt.calkowita_lub_brak("dokument_b_id", w["dokument_b_id"])
    if stara_a is None or stara_b is None or stara_a >= stara_b:
        # Nowa tabela wymaga, żeby pierwszy numer był mniejszy. Zamiana kolejności zmieniłaby odtworzenie.
        c.odmowa(
            _ODRZUCONO,
            zrodla,
            "Para dokumentów nie ma dwóch numerów w rosnącej kolejności.",
            "Popraw rozstrzygnięcie w starym programie.",
        )
        return
    rozstrzygniecie = _dozwolona(c, zrodla, "rozstrzygniecie", odczyt.tekst(w["rozstrzygniecie"]), ROZSTRZYGNIECIA)
    if rozstrzygniecie is None:
        return
    nowa_a = c.nowe_id(Pochodzenie("dokument", str(stara_a)), "dokument")
    nowa_b = c.nowe_id(Pochodzenie("dokument", str(stara_b)), "dokument")
    if nowa_a is None or nowa_b is None:
        c.odmowa(_WISZACE, zrodla, "Rozstrzygnięcie wskazuje dokument, którego nie ma w nowej bazie.", "Sprawdź dokumenty tej pary.")
        return
    wiersz: dict[str, SqlWartosc] = {
        "dokument_a_id": nowa_a,
        "dokument_b_id": nowa_b,
        "rozstrzygniecie": rozstrzygniecie,
    }
    utworzono = odczyt.tekst(w["rozstrzygnieto_ts"])
    if utworzono is not None:
        wiersz["utworzono"] = utworzono
    c.wstaw("rozstrzygniecie_duplikatu", wiersz, zrodla=zrodla, id=nr)


def kolejka(z: Zrodlo, c: Cel) -> None:
    for w in sorted(z.wiersze("kolejka_zadan"), key=_id_wiersza):
        with wiersz_starej(c, "kolejka_zadan", w["id"]):
            _zadanie(w, c)


def _zadanie(w: Mapping[str, int | float | str | bytes | None], c: Cel) -> None:
    """Zadanie starej kolejki jako wiersz `wykonanie_operacji`. Po przeniesieniu jest tylko historią.

    Nowa tabela nie ma miejsca na token, parametry ani stare znaczniki czasu, więc trafiają do `dane_json`,
    skąd odtworzenie je odczyta."""
    nr = odczyt.calkowita_lub_brak("id", w["id"])
    if nr is None:
        raise ValueError("Zadanie kolejki bez id.")
    zrodla = (Pochodzenie("kolejka_zadan", str(nr)),)
    stan_stary = odczyt.tekst(w["stan"])
    stan = STANY_KOLEJKI.get(stan_stary) if stan_stary is not None else None
    rodzaj = odczyt.tekst(w["rodzaj"])
    zlecono = odczyt.tekst(w["zlecono_ts"])
    if stan is None or rodzaj is None or zlecono is None:
        c.odmowa(
            _ODRZUCONO,
            zrodla,
            f"Zadanie kolejki ma nieznany stan „{stan_stary}”, brak rodzaju albo czasu zlecenia.",
            "Popraw zadanie w starym programie przed przeniesieniem.",
        )
        return
    zakonczono_stare = odczyt.tekst(w["zakonczono_ts"])
    if stan in ("wykonane", "blad") and zakonczono_stare is None:
        # Stara kolejka zapisuje czas zakończenia przy każdym zadaniu zakończonym albo z błędem, więc jego brak to uszkodzenie, a nie luka do załatania.
        c.odmowa(
            _ODRZUCONO,
            zrodla,
            f"Zadanie kolejki w stanie „{stan_stary}” nie ma czasu zakończenia, a stara kolejka go zawsze zapisuje.",
            "Popraw zadanie w starym programie przed przeniesieniem.",
        )
        return
    rozpoczeto = odczyt.tekst(w["rozpoczeto_ts"])
    dane = json.dumps(
        {
            "token_operacji": odczyt.tekst(w["token_operacji"]),
            "parametry": odczyt.tekst(w["parametry"]),
            "zakonczono_ts": zakonczono_stare,
            "command_id": odczyt.tekst(w["command_id"]),
            "entity_id": odczyt.tekst(w["entity_id"]),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    # Zadanie w toku albo oczekujące nie ma czasu zakończenia w starej bazie, a nowa baza go wymaga.
    # Bierze się więc czas rozpoczęcia, a gdy go brak, czas zlecenia.
    zakonczono = zakonczono_stare or rozpoczeto or zlecono
    odmowa_json = None
    if stan == "odmowa":
        odmowa_json = json.dumps(
            {
                "kod": _NIESKONCZONE,
                "komunikat": "Zadanie nie zakończyło się w starym programie.",
                "co_dalej": "Sprawdź zadanie w starym programie i wykonaj je ponownie w nowym.",
            },
            ensure_ascii=False,
        )
        c.odmowa(
            _NIESKONCZONE,
            zrodla,
            "Zadanie kolejki nie zakończyło się w starym programie.",
            "Sprawdź zadanie w starym programie i wykonaj je ponownie w nowym.",
        )
    wiersz: dict[str, SqlWartosc] = {
        # Klucz z tokenu nie wystarcza jako 32 znaki, więc identyfikator powstaje z numeru zadania.
        "id_polecenia": hashlib.sha256(f"kolejka_zadan:{nr}".encode("utf-8")).hexdigest()[:32],
        "operacja": f"stary.{rodzaj}",
        "wejscie": "WORKER",
        "osoba": OSOBA_HISTORYCZNA,
        "dane_json": dane,
        "skrot_danych": hashlib.sha256(dane.encode("utf-8")).hexdigest(),
        "stan": stan,
        "wynik_json": odczyt.tekst(w["wynik"]),
        "odmowa_json": odmowa_json,
        "zlecono": zlecono,
        "rozpoczeto": rozpoczeto,
        "zakonczono": zakonczono,
    }
    c.wstaw("wykonanie_operacji", wiersz, zrodla=zrodla)


def plik_oczekujacy(z: Zrodlo, c: Cel) -> None:
    for w in sorted(z.wiersze("plik_oczekujacy"), key=_id_wiersza):
        with wiersz_starej(c, "plik_oczekujacy", w["id"]):
            _oczekujacy(w, c)


def _oczekujacy(w: Mapping[str, int | float | str | bytes | None], c: Cel) -> None:
    nr = odczyt.calkowita_lub_brak("id", w["id"])
    if nr is None:
        raise ValueError("Plik oczekujący bez id.")
    zrodla = (Pochodzenie("plik_oczekujacy", str(nr)),)
    wpis = odczyt.calkowita_lub_brak("wpis_id", w["wpis_id"])
    sciezka = odczyt.tekst(w["sciezka"])
    bajty = w["bajty"]
    czas = odczyt.tekst(w["utworzono_ts"])
    if wpis is None or sciezka is None or not isinstance(bajty, bytes) or czas is None:
        c.odmowa(
            _ODRZUCONO,
            zrodla,
            "Plik oczekujący nie ma wpisu, ścieżki, treści albo czasu.",
            "Popraw wpis w starym programie.",
        )
        return
    dziennik = c.nowe_id(Pochodzenie("dziennik_zdarzen", str(wpis)), "dziennik_zdarzen")
    if dziennik is None:
        c.odmowa(
            _WISZACE,
            zrodla,
            "Plik oczekujący wskazuje wpis dziennika, którego nie ma w nowej bazie.",
            "Sprawdź, czy dziennik został przeniesiony przed plikami oczekującymi.",
        )
        return
    c.wstaw(
        "plik_oczekujacy",
        {"dziennik_id": dziennik, "sciezka": sciezka, "bajty": bajty, "utworzono": czas},
        zrodla=zrodla,
        id=nr,
    )


# Kolejność zależy od faz, nie od kolejności tej listy: każda zależna tabela ma fazę po swoim celu.
# Złożenia i kopie nie wskazują innych tabel starej bazy. Dokumenty idą po wszystkich modułach, bo wskazują ich wiersze.
# Rozstrzygnięcia wskazują dokumenty, a plik oczekujący wpis dziennika.
LADOWANIE: tuple[Ladowanie, ...] = (
    Ladowanie(faza=Faza.ZAPISY, funkcja=zlozenia),
    Ladowanie(faza=Faza.ZAPISY, funkcja=kopie),
    Ladowanie(faza=Faza.DOKUMENTY, funkcja=dokumenty),
    Ladowanie(faza=Faza.ROZSTRZYGNIECIA, funkcja=rozstrzygniecia),
    Ladowanie(faza=Faza.STANY, funkcja=kolejka),
    Ladowanie(faza=Faza.PLIKI_OCZEKUJACE, funkcja=plik_oczekujacy),
)


def _dozwolona(
    c: Cel, zrodla: tuple[Pochodzenie, ...], pole: str, wartosc: str | None, dozwolone: frozenset[str]
) -> str | None:
    if wartosc is not None and wartosc in dozwolone:
        return wartosc
    c.odmowa(
        _ODRZUCONO,
        zrodla,
        f"Program nie zna wartości „{wartosc}” w polu {pole}.",
        "Popraw wpis w starym programie. Nowy układ tej wartości nie ma.",
    )
    return None


def _id_wiersza(w: Mapping[str, int | float | str | bytes | None]) -> int:
    return odczyt.calkowita_lub_brak("id", w["id"]) or 0


def _kwota_brutto(wartosc: int | float | str | bytes | None) -> int | None:
    return None if wartosc is None else na_gr(str(wartosc))


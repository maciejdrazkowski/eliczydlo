"""Przeniesienie starych danych modułu bank: rachunki, wyciągi, pozycje, sprawdzenia, zapłaty i decyzje.

Wiersze trafiają do tabel z N17-1-1 i N17-1-5. Zapłaty składa reguła „Zapłaty z czterech źródeł” z `zaplaty.py`,
a ten plik zapisuje jej wynik i oddaje do sprawy walutę rachunku albo liczbę zapłat, których stara baza nie
rozstrzygnęła. Kartoteka i wyciągi idą w fazie KARTOTEKI, bo zapłaty i decyzje na nie wskazują.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import cast

from eliczydlo.moduly.bank.numer import znormalizuj
from eliczydlo.moduly.bank.skrot import skrot_pozycji, skrot_wyciagu
from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.wartosci import ZlaWartosc, wiersz_starej
from eliczydlo.przeniesienie.zaplaty import StaraZaplata, Strona, ZrodloZaplaty, polacz, zbierz
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc

Wiersz = Mapping[str, int | float | str | bytes | None]

# Czas zapisu w starej bazie jest już w UTC z milisekundami, tak jak w rdzen.py. Inny kształt to zła wartość.
_CZAS_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")
_BRAK_POWODU_WYCOFANIA = "Wycofany w poprzednim programie"
_BRAK_ODPOWIEDZI = "Brak odpowiedzi w poprzednim programie"
_CZYNNY = "Czynny"
_PEWNE = "pewne"
_PLN = "PLN"
_SPRAWA_WALUTY = "bank.waluta_zaplaty"
_SPRAWA_LICZBY = "liczba_zaplat"
_OPIS_WALUTY = (
    "Rachunek nie ma waluty w kartotece, a z niego idzie zapłata faktury. "
    "Podaj walutę tego rachunku, żeby zapłata dostała kwotę w złotych albo w walucie."
)
_OPIS_LICZBY = "Ile było zapłat tej faktury? Ten sam dzień i kwota mogą być jedną wpłatą zapisaną dwa razy."
# Źródło zapłaty i tabela faktury, której dotyczy. Faktura wskazana przez zapłatę musi być w nowej bazie.
_FAKTURY: dict[Strona, str] = {Strona.SPRZEDAZ: "faktura_sprzedazy", Strona.ZAKUP: "faktura_zakupu"}
_KOLUMNY_FAKTUR: dict[Strona, str] = {Strona.SPRZEDAZ: "faktura_sprzedazy_id", Strona.ZAKUP: "faktura_zakupu_id"}
_PRZYDZIALY: dict[Strona, str] = {
    Strona.SPRZEDAZ: "wyciag_pozycja_przypisanie",
    Strona.ZAKUP: "wyciag_pozycja_przypisanie_zakup",
}
_ZRODLA_RACHUNKU: dict[str, str] = {
    "recznie": "recznie",
    "faktura": "faktura",
    "import_z_banku": "wyciag",
    "biala_lista": "wykaz",
}
_CZYJ: dict[str, str] = {"wlasny": "wlasny", "kontrahent": "kontrahent"}
_RODZAJE_REGULY: dict[str, str] = {"podatek": "podatek", "zus": "zus", "prowizja": "prowizja"}
# Rodzaj propozycji: podatek i ZUS to zwykła wpłata, a pusty rodzaj też jest wpłatą.
_RODZAJE_PROPOZYCJI: dict[str, str] = {"podatek": "wplata", "zus": "wplata", "prowizja": "prowizja"}
_DECYZJE_PROPOZYCJI: dict[str, str] = {"zatwierdzona": "przyjeta", "odrzucona": "odrzucona"}
_TYPY_COFNIETEJ_PARY: dict[str, str] = {"sprzedaz": "sprzedaz", "zakup": "zakup"}


@dataclass(frozen=True, slots=True)
class _Pozycja:
    """Pozycja wyciągu z polami, które wchodzą do skrótu i do wiersza nowej tabeli."""

    id: int
    rachunek: str
    data_waluty: date
    data_ksiegowania: date | None
    kwota: Decimal
    saldo_po: Decimal | None
    opis: str
    kontrahent_nazwa: str | None
    kontrahent_rachunek: str | None
    referencja: str | None
    hash_pozycji: str | None
    utworzono: str | None


class _WidokZaplat:
    """Stara baza dla `zbierz`: tylko pozycje o pewnym wskazaniu i waluty rozstrzygnięte sprawą.

    Niepewne wskazanie nie jest zapłatą, więc jego pozycja i przydziały do niej znikają z widoku.
    """

    def __init__(self, z: Zrodlo, pewne: Mapping[int, Wiersz], waluty: Mapping[str, str]) -> None:
        self._z = z
        self._pewne = pewne
        self._waluty = waluty

    def wiersze(self, tabela: str) -> Iterator[Wiersz]:
        if tabela == "wyciag_pozycja":
            return iter(self._pewne.values())
        if tabela in _PRZYDZIALY.values():
            return (a for a in self._z.wiersze(tabela) if a["pozycja_id"] in self._pewne)
        if tabela == "rachunek_bankowy":
            return (self._z_waluta(w) for w in self._z.wiersze(tabela))
        return self._z.wiersze(tabela)

    def _z_waluta(self, w: Wiersz) -> Wiersz:
        rachunek_id = w["id"]
        if isinstance(rachunek_id, int) and str(rachunek_id) in self._waluty and not odczyt.tekst(w["waluta"]):
            return {**w, "waluta": self._waluty[str(rachunek_id)]}
        return w


def kartoteki(z: Zrodlo, c: Cel) -> None:
    for w in _po_id(z.wiersze("rachunek_bankowy")):
        with wiersz_starej(c, "rachunek_bankowy", w["id"]):
            _rachunek(w, c)
    for w in _po_id(z.wiersze("bank_regula")):
        with wiersz_starej(c, "bank_regula", w["id"]):
            _regula(w, c)


def wyciagi(z: Zrodlo, c: Cel) -> None:
    for w in _po_id(z.wiersze("bank_wyciag")):
        with wiersz_starej(c, "bank_wyciag", w["id"]):
            _wyciag(w, c)
    pozycje = _pozycje(z, c)
    skroty = _skroty_pozycji(pozycje)
    for p in pozycje:
        wiersz: dict[str, SqlWartosc] = {
            "wyciag_id": None,
            "kolejnosc": None,
            "rachunek": p.rachunek,
            # Stara baza nie zapisywała waluty pozycji, więc zostaje NULL, a waluta bierze się z rachunku.
            "waluta": None,
            "data_waluty": p.data_waluty.isoformat(),
            "data_ksiegowania": _iso(p.data_ksiegowania),
            "kwota_wal": format(p.kwota, "f"),
            "saldo_po_wal": None if p.saldo_po is None else format(p.saldo_po, "f"),
            "opis": p.opis,
            "kontrahent_nazwa": p.kontrahent_nazwa,
            "kontrahent_rachunek": p.kontrahent_rachunek,
            "referencja": p.referencja,
            "skrot": skroty[p.id],
            "skrot_poprzedni": p.hash_pozycji,
        }
        _ustaw_czas(wiersz, "utworzono", p.utworzono)
        c.wstaw("wyciag_pozycja", wiersz, zrodla=(Pochodzenie("wyciag_pozycja", str(p.id)),), id=p.id)


def sprawdzenia(z: Zrodlo, c: Cel) -> None:
    """Sprawdzenia kontrahentów i zawiadomienia. Wskazują faktury zakupu, więc idą po fakturach w fazie ZAPISY."""
    for w in _po_id(z.wiersze("weryfikacja_rachunku")):
        with wiersz_starej(c, "weryfikacja_rachunku", w["id"]):
            _weryfikacja(w, c)
    for w in _po_id(z.wiersze("status_vat_dostawcy_na_dzien")):
        with wiersz_starej(c, "status_vat_dostawcy_na_dzien", w["id"]):
            _status_vat_dostawcy(w, c)
    # Kartoteka kontrahentów nie ma numeru wiersza, jej kluczem jest NIP (tak jak w opisie rdzenia).
    for w in sorted(z.wiersze("kontrahenci_cache"), key=lambda r: str(r["nip"])):
        with wiersz_starej(c, "kontrahenci_cache", w["nip"]):
            _status_vat_kartoteki(w, c)
    for w in _po_id(z.wiersze("zawiadomienie_zaw_nr")):
        with wiersz_starej(c, "zawiadomienie_zaw_nr", w["id"]):
            _zawiadomienie(w, c)


def zaplaty(z: Zrodlo, c: Cel) -> None:
    """Zapłaty faktur z czterech źródeł. Grupy składa `polacz`, a tu zapisuje się każda zapłata."""
    pewne = _pewne_pozycje(z)
    # Przydział niesie pozycję i starą flagę podziału. Flaga istnieje tylko w tabeli zakupu, więc sprzedaż daje brak.
    przydzialy: dict[tuple[str, str], tuple[str, int | None]] = {}
    for tabela in _PRZYDZIALY.values():
        for a in z.wiersze(tabela):
            with wiersz_starej(c, tabela, a["id"]):
                mpp = _flaga_lub_brak("zaplata_mpp", a.get("zaplata_mpp"))
                przydzialy[(tabela, str(a["id"]))] = (str(a["pozycja_id"]), mpp)
    for strona, fid in _faktury_zaplat(z, pewne):
        tabela = _FAKTURY[strona]
        faktura = _wiersz_po_id(z.wiersze(tabela), fid)
        if faktura is None:
            c.odmowa(
                "przeniesienie.wiszace_wskazanie",
                (Pochodzenie(tabela, str(fid)),),
                f"Zapłata wskazuje fakturę nr {fid}, której nie ma w starej bazie.",
                "Popraw wskazanie w starym programie i ponów przeniesienie.",
            )
            continue
        brutto = _brutto(c, tabela, faktura)
        nowa_faktura = c.nowe_id(Pochodzenie(tabela, str(fid)), tabela)
        if nowa_faktura is None:
            # Zapłata bez faktury w nowej bazie zniknęłaby po cichu, więc to odmowa, a nie pominięcie.
            c.odmowa(
                "przeniesienie.wiszace_wskazanie",
                (Pochodzenie(tabela, str(fid)),),
                f"Zapłata wskazuje fakturę {tabela} nr {fid}, której nie ma w nowej bazie.",
                "Sprawdź, czy przeniesienie faktur dopisało tę fakturę, i ponów przeniesienie.",
            )
            continue
        if brutto is None:
            continue
        kolumna = _KOLUMNY_FAKTUR[strona]
        pozycje_faktury = [p for p in pewne.values() if p[kolumna] == fid]
        pozycje_faktury += [
            pewne[pid]
            for a in z.wiersze(_PRZYDZIALY[strona])
            if a[kolumna] == fid and isinstance(pid := a["pozycja_id"], int) and pid in pewne
        ]
        waluty = _waluty_rachunkow(z, c, pozycje_faktury, odczyt.tekst(faktura["waluta"]))
        widok = cast(Zrodlo, _WidokZaplat(z, pewne, waluty))
        zaplaty_faktury = zbierz(c, widok, strona, fid)

        def pytaj(wiersze: tuple[StaraZaplata, ...], opcje: tuple[str, ...]) -> str | None:
            return c.sprawa(_SPRAWA_LICZBY, tuple(w.zrodlo for w in wiersze), _OPIS_LICZBY, opcje)

        for grupa in polacz(zaplaty_faktury, brutto, pytaj).zaplaty:
            _zapisz_zaplate(c, grupa, strona, nowa_faktura, przydzialy)


def decyzje(z: Zrodlo, c: Cel) -> None:
    for w in _po_id(z.wiersze("bank_propozycja_decyzja")):
        with wiersz_starej(c, "bank_propozycja_decyzja", w["id"]):
            _propozycja_decyzji(w, c)
    for w in _po_id(z.wiersze("wyciag_pozycja_bez_dopasowania")):
        with wiersz_starej(c, "wyciag_pozycja_bez_dopasowania", w["id"]):
            _bez_dopasowania(w, c)
    for w in _po_id(z.wiersze("wyciag_pozycja_cofnieta_para")):
        with wiersz_starej(c, "wyciag_pozycja_cofnieta_para", w["id"]):
            _cofnieta_para(w, c)
    for w in _po_id(z.wiersze("bank_propozycja_wplata")):
        with wiersz_starej(c, "bank_propozycja_wplata", w["id"]):
            _propozycja_wplaty(w, c)
    for w in _po_id(z.wiersze("bank_rozjazd_decyzja")):
        with wiersz_starej(c, "bank_rozjazd_decyzja", w["id"]):
            _rozjazd(w, c)


LADOWANIE: tuple[Ladowanie, ...] = (
    Ladowanie(Faza.KARTOTEKI, kartoteki),
    Ladowanie(Faza.DOKUMENTY, wyciagi),
    Ladowanie(Faza.DOKUMENTY, sprawdzenia),
    Ladowanie(Faza.ZAPISY, zaplaty),
    Ladowanie(Faza.DECYZJE_I_OBLICZENIA, decyzje),
)


def _rachunek(w: Wiersz, c: Cel) -> None:
    nr = odczyt.calkowita("id", w["id"])
    iban = _tekst("iban", w["iban"])
    aktywny = _flaga("aktywny", w["aktywny"])
    utworzono = _czas("utworzono_ts", w["utworzono_ts"])
    wycofano: str | None = None
    powod: str | None = None
    if aktywny == 0 and _flaga("domyslny", w["domyslny"]) == 1:
        # Nowa baza nie przyjmuje wycofanego rachunku domyślnego, a program nie wybiera za użytkownika nowego.
        c.odmowa(
            "bank.domyslny_wycofany",
            (Pochodzenie("rachunek_bankowy", str(nr)),),
            "Rachunek jest wycofany, a jest oznaczony jako domyślny, czego nowa baza nie przyjmuje.",
            "Wskaż inny domyślny rachunek w starym programie i ponów przeniesienie.",
        )
        return
    if aktywny == 0:
        # Wycofany rachunek dostaje dzień z chwili zapisu, bo stara baza go nie miała. Powód zostaje, a gdy go nie było, dostaje tekst.
        if utworzono is None:
            raise ZlaWartosc("utworzono_ts", None, "czas zapisu wycofanego rachunku")
        wycofano = utworzono
        powod = _tekst_lub_brak(w["powod_dezaktywacji"]) or _BRAK_POWODU_WYCOFANIA
    wiersz: dict[str, SqlWartosc] = {
        "czyj": _slownik("wlasciciel_typ", w["wlasciciel_typ"], _CZYJ),
        "nip": _tekst_lub_brak(w["wlasciciel_nip"]),
        "nazwa": _tekst("wlasciciel_nazwa", w["wlasciciel_nazwa"]),
        "numer": iban,
        "numer_norm": znormalizuj(iban),
        "bank": _tekst_lub_brak(w["nazwa_banku"]),
        "waluta": _tekst_lub_brak(w["waluta"]),
        "rodzaj": None,
        "zrodlo": _slownik("zrodlo", w["zrodlo"], _ZRODLA_RACHUNKU),
        "zrodlo_dzien": None,
        "domyslny": _flaga("domyslny", w["domyslny"]),
        "od": None,
        "do": None,
        "wycofano": wycofano,
        "powod_wycofania": powod,
    }
    _ustaw_czas(wiersz, "utworzono", utworzono)
    c.wstaw("rachunek_bankowy", wiersz, zrodla=(Pochodzenie("rachunek_bankowy", str(nr)),), id=nr)


def _regula(w: Wiersz, c: Cel) -> None:
    nr = odczyt.calkowita("id", w["id"])
    aktywna = _flaga("aktywna", w["aktywna"])
    utworzono = _czas("utworzono_ts", w["utworzono_ts"])
    wycofano: str | None = None
    if aktywna == 0:
        if utworzono is None:
            raise ZlaWartosc("utworzono_ts", None, "czas zapisu wycofanej reguły")
        wycofano = utworzono
    wiersz: dict[str, SqlWartosc] = {
        "wzorzec": _tekst("wzorzec", w["wzorzec"]),
        "rodzaj": _slownik("rodzaj", w["rodzaj"], _RODZAJE_REGULY),
        "etykieta": _tekst("etykieta", w["etykieta"]),
        "z_pozycji_id": None,
        "wycofano": wycofano,
    }
    _ustaw_czas(wiersz, "utworzono", utworzono)
    c.wstaw("bank_regula", wiersz, zrodla=(Pochodzenie("bank_regula", str(nr)),), id=nr)


def _wyciag(w: Wiersz, c: Cel) -> None:
    nr = odczyt.calkowita("id", w["id"])
    rachunek = znormalizuj(odczyt.rachunek_wlasny("rachunek_wlasny", w["rachunek_wlasny"]))
    numer = _tekst_lub_brak(w["numer"])
    saldo_otwarcia = _kwota_lub_brak("saldo_otwarcia", w["saldo_otwarcia"])
    saldo_zamkniecia = _kwota_lub_brak("saldo_zamkniecia", w["saldo_zamkniecia"])
    data_otwarcia = _data_lub_brak("data_otwarcia", w["data_otwarcia"])
    data_zamkniecia = _data_lub_brak("data_zamkniecia", w["data_zamkniecia"])
    if saldo_otwarcia is None:
        # Skrót wyciągu bez salda otwarcia liczy się z jego pozycji, a stara baza nie wiąże pozycji z wyciągiem.
        # Zgadywanie grozi zderzeniem skrótów, więc taki wyciąg jest odmową, a nie wpisem.
        raise ZlaWartosc("saldo_otwarcia", None, "saldo otwarcia wyciągu")
    skrot = skrot_wyciagu(
        rachunek=rachunek,
        numer=numer,
        data_otwarcia=data_otwarcia,
        saldo_otwarcia=saldo_otwarcia,
        data_zamkniecia=data_zamkniecia,
        saldo_zamkniecia=saldo_zamkniecia,
        skroty_pozycji=(),
    )
    wiersz: dict[str, SqlWartosc] = {
        "rachunek": rachunek,
        "format": "mt940",
        "numer": numer,
        "waluta": None,
        "saldo_otwarcia_wal": _tekst_kwoty(saldo_otwarcia),
        "saldo_zamkniecia_wal": _tekst_kwoty(saldo_zamkniecia),
        "data_otwarcia": _iso(data_otwarcia),
        "data_zamkniecia": _iso(data_zamkniecia),
        "suma_pliku_wal": None,
        "nazwa_pliku": _tekst("zrodlo_pliku", w["zrodlo_pliku"]),
        "plik_id": None,
        "skrot": skrot,
        "skrot_poprzedni": _tekst_lub_brak(w["hash_wyciagu"]),
    }
    _ustaw_czas(wiersz, "utworzono", _czas("utworzono_ts", w["utworzono_ts"]))
    c.wstaw("wyciag", wiersz, zrodla=(Pochodzenie("bank_wyciag", str(nr)),), id=nr)


def _pozycje(z: Zrodlo, c: Cel) -> list[_Pozycja]:
    wynik: list[_Pozycja] = []
    for w in _po_id(z.wiersze("wyciag_pozycja")):
        with wiersz_starej(c, "wyciag_pozycja", w["id"]):
            wynik.append(_pozycja(w))
    return wynik


def _pozycja(w: Wiersz) -> _Pozycja:
    return _Pozycja(
        id=odczyt.calkowita("id", w["id"]),
        rachunek=znormalizuj(odczyt.rachunek_wlasny("rachunek_wlasny", w["rachunek_wlasny"])),
        data_waluty=odczyt.data("data_waluty", w["data_waluty"]),
        data_ksiegowania=_data_lub_brak("data_ksiegowania", w["data_ksiegowania"]),
        kwota=_kwota("kwota", w["kwota"]),
        saldo_po=_kwota_lub_brak("saldo_po", w["saldo_po"]),
        opis=_tekst_zachowany("opis", w["opis"]),
        kontrahent_nazwa=_tekst_lub_brak(w["kontrahent_nazwa"]),
        kontrahent_rachunek=_tekst_lub_brak(w["kontrahent_rachunek"]),
        referencja=_tekst_lub_brak(w["nr_referencyjny_banku"]),
        hash_pozycji=_tekst_lub_brak(w["hash_pozycji"]),
        utworzono=_czas("utworzono_ts", w["utworzono_ts"]),
    )


def _skroty_pozycji(pozycje: Iterable[_Pozycja]) -> dict[int, str]:
    """Skrót każdej pozycji. Ta sama para pól w kilku pozycjach dostaje kolejny numer wystąpienia po starym id.

    Dzięki temu dwie identyczne operacje nie zderzają się na kolumnie `skrot`, a skrót nie zależy od tego,
    który wiersz starej bazy był pierwszy przy wczytaniu.
    """
    wystapienia: Counter[tuple[object, ...]] = Counter()
    wynik: dict[int, str] = {}
    for p in sorted(pozycje, key=lambda poz: poz.id):
        klucz = (
            p.rachunek,
            p.data_waluty,
            p.data_ksiegowania,
            p.kwota,
            p.saldo_po,
            p.opis,
            p.kontrahent_rachunek,
            p.referencja,
        )
        wystapienia[klucz] += 1
        wynik[p.id] = skrot_pozycji(
            rachunek=p.rachunek,
            data_waluty=p.data_waluty,
            data_ksiegowania=p.data_ksiegowania,
            kwota=p.kwota,
            saldo_po=p.saldo_po,
            opis=p.opis,
            kontrahent_rachunek=p.kontrahent_rachunek,
            referencja=p.referencja,
            numer=wystapienia[klucz],
        )
    return wynik


def _weryfikacja(w: Wiersz, c: Cel) -> None:
    nr = odczyt.calkowita("id", w["id"])
    wynik = _flaga_lub_brak("przypisany", w["przypisany"])
    blad = _tekst_lub_brak(w["blad"])
    if wynik is None and blad is None:
        # Sprawdzenie bez wyniku i bez błędu nie ma odpowiedzi, więc bez tego tekstu wiersz łamałby CHECK.
        blad = _BRAK_ODPOWIEDZI
    wiersz: dict[str, SqlWartosc] = {
        "rodzaj": "rachunek",
        "nip": _tekst("nip", w["nip"]),
        "rachunek_podany": _tekst_lub_brak(w["rachunek"]),
        "rachunek": _tekst("rachunek_znormalizowany", w["rachunek_znormalizowany"]),
        "na_dzien": odczyt.data("data_sprawdzenia", w["data_sprawdzenia"]).isoformat(),
        "wynik": wynik,
        "id_zapytania": _tekst_lub_brak(w["request_id"]),
        "chwila_zapytania": _czas("request_datetime", w["request_datetime"]),
        "blad": blad,
        "faktura_zakupu_id": _nowa_faktura_zakupu(c, w["faktura_zakupu_id"]),
        "kwota_transakcji_gr": odczyt.kwota_gr_lub_brak("kwota_transakcji", w["kwota_transakcji"]),
    }
    _ustaw_czas(wiersz, "utworzono", _czas("utworzono_ts", w["utworzono_ts"]))
    c.wstaw("kontrahent_sprawdzenie", wiersz, zrodla=(Pochodzenie("weryfikacja_rachunku", str(nr)),))


def _status_vat_dostawcy(w: Wiersz, c: Cel) -> None:
    nr = odczyt.calkowita("id", w["id"])
    wiersz: dict[str, SqlWartosc] = {
        "rodzaj": "status_vat",
        "nip": _tekst("nip", w["nip"]),
        "rachunek_podany": None,
        "rachunek": None,
        "na_dzien": odczyt.data("dzien", w["dzien"]).isoformat(),
        "wynik": _wynik_statusu(w["status_vat"]),
        "id_zapytania": _tekst_lub_brak(w["request_id"]),
        "chwila_zapytania": None,
        "blad": None,
        "faktura_zakupu_id": None,
        "kwota_transakcji_gr": None,
    }
    _ustaw_czas(wiersz, "utworzono", _czas("utworzono_ts", w["utworzono_ts"]))
    c.wstaw("kontrahent_sprawdzenie", wiersz, zrodla=(Pochodzenie("status_vat_dostawcy_na_dzien", str(nr)),))


def _status_vat_kartoteki(w: Wiersz, c: Cel) -> None:
    """Status VAT z kartoteki kontrahentów. Wiersz bez statusu nie ma czego sprawdzać, więc nic nie wchodzi."""
    if w["status_vat"] is None:
        return
    wiersz: dict[str, SqlWartosc] = {
        "rodzaj": "status_vat",
        "nip": _tekst("nip", w["nip"]),
        "rachunek_podany": None,
        "rachunek": None,
        # Dzień sprawdzenia to dzień zapisu, czyli pierwsze dziesięć znaków czasu RRRR-MM-DD.
        "na_dzien": odczyt.data("data_zapisu", _napis_dnia(w["data_zapisu"])).isoformat(),
        "wynik": _wynik_statusu(w["status_vat"]),
        "id_zapytania": None,
        "chwila_zapytania": None,
        "blad": None,
        "faktura_zakupu_id": None,
        "kwota_transakcji_gr": None,
    }
    c.wstaw("kontrahent_sprawdzenie", wiersz, zrodla=(Pochodzenie("kontrahenci_cache", str(w["nip"])),))


def _zawiadomienie(w: Wiersz, c: Cel) -> None:
    nr = odczyt.calkowita("id", w["id"])
    utworzono = _czas("utworzono_ts", w["utworzono_ts"])
    if utworzono is None:
        raise ZlaWartosc("utworzono_ts", None, "czas zapisu zawiadomienia")
    wiersz: dict[str, SqlWartosc] = {
        "nip": _tekst("nip", w["nip"]),
        "rachunek": _tekst("rachunek_znormalizowany", w["rachunek_znormalizowany"]),
        "pierwszy_przelew": None,
        "data_zlozenia": odczyt.data("data_zlozenia", w["data_zlozenia"]).isoformat(),
        "koryguje_id": None,
        "powod_korekty": None,
        "utworzono": utworzono,
    }
    # Zawiadomienie ze starej bazy było już zatwierdzone, więc czas zapisu jest też czasem zatwierdzenia.
    c.wstaw(
        "zawiadomienie_zaw_nr",
        wiersz,
        zrodla=(Pochodzenie("zawiadomienie_zaw_nr", str(nr)),),
        id=nr,
        zatwierdzono=utworzono,
    )


def _zapisz_zaplate(
    c: Cel,
    grupa: tuple[StaraZaplata, ...],
    strona: Strona,
    nowa_faktura: int,
    przydzialy: Mapping[tuple[str, str], tuple[str, int | None]],
) -> None:
    wyciagowe = [w for w in grupa if w.rodzaj in (ZrodloZaplaty.WYCIAG, ZrodloZaplaty.PRZYDZIAL)]
    bez_rachunku = [w for w in grupa if w.rodzaj is ZrodloZaplaty.BEZ_RACHUNKU]
    zrodla = tuple(w.zrodlo for w in grupa)
    sposob: str
    rep: StaraZaplata
    nowa_pozycja: int | None = None
    podzielona: int | None = None
    wyciag_kwota: str | None = None
    if wyciagowe:
        rep = wyciagowe[0]
        pozycja, podzielona = _pozycja_przydzialu(rep, przydzialy)
        nowe = None if pozycja is None else c.nowe_id(pozycja, "wyciag_pozycja")
        if nowe is None:
            c.odmowa(
                "przeniesienie.wiszace_wskazanie",
                zrodla,
                "Zapłata z wyciągu wskazuje pozycję, której nie ma w nowej bazie.",
                "Sprawdź, czy pozycja wyciągu została przeniesiona, i ponów przeniesienie.",
            )
            return
        sposob = "wyciag"
        nowa_pozycja = nowe
        wyciag_kwota = _kwota_wyciagu(rep)
    elif bez_rachunku:
        rep = bez_rachunku[0]
        sposob = "poza_rachunkiem"
    else:
        # Grupa z samego wpisu ręcznego VAT należy do modułu vat, więc bank jej nie zapisuje.
        return
    wiersz: dict[str, SqlWartosc] = {
        "data": rep.data.isoformat(),
        "kwota_gr": rep.kwota_gr,
        "waluta": rep.waluta,
        "kwota_wal": None if rep.kwota_wal is None else format(rep.kwota_wal, "f"),
        "sposob": sposob,
        "podzielona": podzielona,
        "rodzaj_zapisu": "pierwotny",
        "wyciag_pozycja_id": nowa_pozycja,
        "wyciag_kwota_wal": wyciag_kwota,
        _KOLUMNY_FAKTUR[strona]: nowa_faktura,
    }
    c.wstaw("zaplata", wiersz, zrodla=zrodla)


def _propozycja_decyzji(w: Wiersz, c: Cel) -> None:
    nr = odczyt.calkowita("id", w["id"])
    wiersz: dict[str, SqlWartosc] = {
        "pozycja_id": _nowe(c, "wyciag_pozycja", "wyciag_pozycja", w["pozycja_id"], "pozycja_id"),
        "rodzaj": _rodzaj_propozycji(w["rodzaj"]),
        "decyzja": _slownik("decyzja", w["decyzja"], _DECYZJE_PROPOZYCJI),
        # Rodzaj z poprzedniego programu zostaje w `rodzaj_platnosci`, żeby odtworzenie go odczytało.
        "rodzaj_platnosci": _tekst_lub_brak(w["rodzaj"]),
        "okres": _tekst_lub_brak(w["okres"]),
        "data_wplaty": _iso(_data_lub_brak("data_wplaty", w["data_wplaty"])),
    }
    _ustaw_czas(wiersz, "utworzono", _czas("rozstrzygnieto_ts", w["rozstrzygnieto_ts"]))
    c.wstaw("wyciag_pozycja_decyzja", wiersz, zrodla=(Pochodzenie("bank_propozycja_decyzja", str(nr)),))


def _bez_dopasowania(w: Wiersz, c: Cel) -> None:
    nr = odczyt.calkowita("id", w["id"])
    wiersz: dict[str, SqlWartosc] = {
        "pozycja_id": _nowe(c, "wyciag_pozycja", "wyciag_pozycja", w["pozycja_id"], "pozycja_id"),
        "rodzaj": "bez_faktury",
        "decyzja": "przyjeta",
    }
    _ustaw_czas(wiersz, "utworzono", _czas("rozstrzygnieto_ts", w["rozstrzygnieto_ts"]))
    c.wstaw(
        "wyciag_pozycja_decyzja",
        wiersz,
        zrodla=(Pochodzenie("wyciag_pozycja_bez_dopasowania", str(nr)),),
    )


def _cofnieta_para(w: Wiersz, c: Cel) -> None:
    nr = odczyt.calkowita("id", w["id"])
    typ = _slownik("typ", w["typ"], _TYPY_COFNIETEJ_PARY)
    tabela = "faktura_sprzedazy" if typ == "sprzedaz" else "faktura_zakupu"
    wiersz: dict[str, SqlWartosc] = {
        "pozycja_id": _nowe(c, "wyciag_pozycja", "wyciag_pozycja", w["pozycja_id"], "pozycja_id"),
        "rodzaj": "nie_ta_faktura",
        "decyzja": "przyjeta",
        _KOLUMNY_FAKTUR[Strona.SPRZEDAZ if typ == "sprzedaz" else Strona.ZAKUP]: _nowe(
            c, tabela, tabela, w["faktura_id"], "faktura_id"
        ),
    }
    c.wstaw("wyciag_pozycja_decyzja", wiersz, zrodla=(Pochodzenie("wyciag_pozycja_cofnieta_para", str(nr)),))


def _propozycja_wplaty(w: Wiersz, c: Cel) -> None:
    nr = odczyt.calkowita("id", w["id"])
    wiersz: dict[str, SqlWartosc] = {
        "pozycja_id": _nowe(c, "wyciag_pozycja", "wyciag_pozycja", w["pozycja_id"], "pozycja_id"),
        "wplata_id": _nowe(c, "wplata", "wplata", w["wplata_id"], "wplata_id"),
        "wplata_utworzona": _flaga("wplata_utworzona", w["wplata_utworzona"]),
    }
    c.wstaw("wyciag_pozycja_wplata", wiersz, zrodla=(Pochodzenie("bank_propozycja_wplata", str(nr)),), id=nr)


def _rozjazd(w: Wiersz, c: Cel) -> None:
    nr = odczyt.calkowita("id", w["id"])
    poprzedni = w["poprzedni_wyciag_id"]
    wiersz: dict[str, SqlWartosc] = {
        "wyciag_id": _nowe(c, "bank_wyciag", "wyciag", w["wyciag_id"], "wyciag_id"),
        "poprzedni_wyciag_id": None if poprzedni is None else _nowe(c, "bank_wyciag", "wyciag", poprzedni, "poprzedni_wyciag_id"),
        "roznica_wal": None,
        "powod": _tekst("uzasadnienie", w["uzasadnienie"]),
        "cofa_id": None,
        "powod_cofniecia": None,
    }
    _ustaw_czas(wiersz, "utworzono", _czas("rozstrzygnieto_ts", w["rozstrzygnieto_ts"]))
    c.wstaw("wyciag_rozjazd_decyzja", wiersz, zrodla=(Pochodzenie("bank_rozjazd_decyzja", str(nr)),), id=nr)


def _waluty_rachunkow(
    z: Zrodlo, c: Cel, pozycje: list[Wiersz], waluta_faktury: str | None
) -> dict[str, str]:
    """Rozstrzyga walutę rachunków bez waluty w kartotece, z których idzie zapłata tej faktury.

    Bez waluty faktury nie ma z czym pytać, więc rachunek zostaje bez waluty, a zapłata dostaje odmowę.
    """
    if waluta_faktury is None:
        return {}
    kluczowe = {odczyt.klucz_rachunku(odczyt.tekst(p["rachunek_wlasny"])) for p in pozycje}
    wybory = tuple(dict.fromkeys((_PLN, waluta_faktury)))
    wynik: dict[str, str] = {}
    for r in z.wiersze("rachunek_bankowy"):
        if odczyt.tekst(r["waluta"]) or odczyt.klucz_rachunku(odczyt.tekst(r["iban"])) not in kluczowe:
            continue
        rachunek_id = str(r["id"])
        odpowiedz = c.sprawa(
            _SPRAWA_WALUTY,
            (Pochodzenie("rachunek_bankowy", rachunek_id),),
            _OPIS_WALUTY,
            wybory,
        )
        if odpowiedz is not None:
            wynik[rachunek_id] = odpowiedz
    return wynik


def _pewne_pozycje(z: Zrodlo) -> dict[int, Wiersz]:
    wynik: dict[int, Wiersz] = {}
    for w in z.wiersze("wyciag_pozycja"):
        klucz = w["id"]
        if isinstance(klucz, int) and w["pewnosc_dopasowania"] == _PEWNE:
            wynik[klucz] = w
    return wynik


def _faktury_zaplat(z: Zrodlo, pewne: Mapping[int, Wiersz]) -> list[tuple[Strona, int]]:
    """Faktury, których zapłaty trzeba złożyć. Niepewne wskazanie nie jest zapłatą, więc nie wskazuje faktury."""
    wynik: set[tuple[Strona, int]] = set()
    for p in pewne.values():
        for strona in (Strona.SPRZEDAZ, Strona.ZAKUP):
            fid = p[_KOLUMNY_FAKTUR[strona]]
            if isinstance(fid, int):
                wynik.add((strona, fid))
    for strona, tabela in _PRZYDZIALY.items():
        for a in z.wiersze(tabela):
            fid = a[_KOLUMNY_FAKTUR[strona]]
            if isinstance(fid, int) and a["pozycja_id"] in pewne:
                wynik.add((strona, fid))
    for b in z.wiersze("zaplata_bez_rachunku"):
        fid = b["faktura_zakupu_id"]
        if isinstance(fid, int):
            wynik.add((Strona.ZAKUP, fid))
    return sorted(wynik, key=lambda para: (para[0].name, para[1]))


def _brutto(c: Cel, tabela: str, faktura: Wiersz) -> int | None:
    with wiersz_starej(c, tabela, faktura["id"]):
        return _kwota_gr("brutto", faktura["brutto"])
    return None


def _pozycja_przydzialu(
    zapl: StaraZaplata, przydzialy: Mapping[tuple[str, str], tuple[str, int | None]]
) -> tuple[Pochodzenie | None, int | None]:
    """Pozycja wyciągu zapłaty i flaga podziału. Dopasowanie wprost nie ma przydziału, więc flagi też nie ma."""
    if zapl.rodzaj is ZrodloZaplaty.WYCIAG:
        return Pochodzenie("wyciag_pozycja", zapl.zrodlo.stare_id), None
    pozycja_id, mpp = przydzialy.get((zapl.zrodlo.stara_tabela, zapl.zrodlo.stare_id), (None, None))
    return (None if pozycja_id is None else Pochodzenie("wyciag_pozycja", pozycja_id)), mpp


def _kwota_wyciagu(zapl: StaraZaplata) -> str:
    """Część przelewu w walucie rachunku, zawsze dodatnia. Bez kwoty walutowej bierze się złotówki z pozycji."""
    if zapl.kwota_wal is not None:
        return format(abs(zapl.kwota_wal), "f")
    if zapl.kwota_gr is None:
        raise ValueError("Zapłata z wyciągu bez kwoty w złotych i bez kwoty walutowej.")
    return format(abs(Decimal(zapl.kwota_gr).scaleb(-2)), "f")


def _nowa_faktura_zakupu(c: Cel, fid: object) -> int | None:
    if fid is None:
        return None
    return _nowe(c, "faktura_zakupu", "faktura_zakupu", fid, "faktura_zakupu_id")


def _nowe(c: Cel, stara: str, nowa: str, stare_id: object, pole: str) -> int:
    """Numer nowego wiersza, na który wskazuje stare id. Brak wiersza to zła wartość, bo wskazanie wisiałoby w powietrzu."""
    nowe = c.nowe_id(Pochodzenie(stara, str(stare_id)), nowa)
    if nowe is None:
        raise ZlaWartosc(pole, stare_id, f"wiersz tabeli {nowa} w nowej bazie")
    return nowe


def _rodzaj_propozycji(wartosc: object) -> str:
    if odczyt.tekst(wartosc) is None:
        return "wplata"
    return _slownik("rodzaj", wartosc, _RODZAJE_PROPOZYCJI)


def _wynik_statusu(wartosc: object) -> int:
    # Status inny niż „Czynny” daje wynik 0, a brak statusu też jest innym statusem.
    return 1 if odczyt.tekst(wartosc) == _CZYNNY else 0


def _wiersz_po_id(wiersze: Iterable[Wiersz], klucz: int) -> Wiersz | None:
    for w in wiersze:
        if w["id"] == klucz:
            return w
    return None


def _po_id(wiersze: Iterable[Wiersz]) -> list[Wiersz]:
    return sorted(wiersze, key=_klucz_id)


def _klucz_id(w: Wiersz) -> int:
    klucz = w["id"]
    return klucz if isinstance(klucz, int) else 0


def _ustaw_czas(wiersz: dict[str, SqlWartosc], kolumna: str, czas: str | None) -> None:
    # Brak czasu zostawia kolumnę pustą, a `wstaw` wpisze wtedy chwilę przeniesienia.
    if czas is not None:
        wiersz[kolumna] = czas


def _czas(pole: str, wartosc: object) -> str | None:
    """Czas zapisu bez przeliczenia. Stara baza zapisuje go już w UTC, a inny kształt to odmowa, nie zgadywanie."""
    if wartosc is None:
        return None
    napis = odczyt.tekst(wartosc)
    if napis is None or not _CZAS_UTC.fullmatch(napis):
        raise ZlaWartosc(pole, wartosc, "czas UTC RRRR-MM-DDTGG:MM:SS.SSSZ")
    return napis


def _napis_dnia(wartosc: object) -> str:
    napis = odczyt.tekst(wartosc)
    if napis is None:
        raise ZlaWartosc("data_zapisu", wartosc, "data zapisu")
    return napis[:10]


def _tekst(pole: str, wartosc: object) -> str:
    napis = odczyt.tekst(wartosc)
    if napis is None or not napis.strip():
        raise ZlaWartosc(pole, wartosc, "tekst niepusty")
    return napis


def _tekst_zachowany(pole: str, wartosc: object) -> str:
    """Tekst, który może być pusty, ale nie może być brakiem."""
    napis = odczyt.tekst(wartosc)
    if napis is None:
        raise ZlaWartosc(pole, wartosc, "tekst")
    return napis


def _tekst_lub_brak(wartosc: object) -> str | None:
    napis = odczyt.tekst(wartosc)
    return None if napis is None or not napis.strip() else napis


def _slownik(pole: str, wartosc: object, dozwolone: Mapping[str, str]) -> str:
    napis = odczyt.tekst(wartosc)
    if napis is None or napis not in dozwolone:
        raise ZlaWartosc(pole, wartosc, "jedna z wartości: " + ", ".join(sorted(dozwolone)))
    return dozwolone[napis]


def _flaga(pole: str, wartosc: object) -> int:
    liczba = odczyt.calkowita(pole, wartosc)
    if liczba not in (0, 1):
        raise ZlaWartosc(pole, wartosc, "0 albo 1")
    return liczba


def _flaga_lub_brak(pole: str, wartosc: object) -> int | None:
    return None if wartosc is None else _flaga(pole, wartosc)


def _data_lub_brak(pole: str, wartosc: object) -> date | None:
    return None if wartosc is None else odczyt.data(pole, wartosc)


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _kwota_gr(pole: str, wartosc: object) -> int:
    grosze = odczyt.kwota_gr_lub_brak(pole, wartosc)
    if grosze is None:
        raise ZlaWartosc(pole, wartosc, "kwota w złotych")
    return grosze


def _kwota(pole: str, wartosc: object) -> Decimal:
    return Decimal(_kwota_gr(pole, wartosc)).scaleb(-2)


def _kwota_lub_brak(pole: str, wartosc: object) -> Decimal | None:
    grosze = odczyt.kwota_gr_lub_brak(pole, wartosc)
    return None if grosze is None else Decimal(grosze).scaleb(-2)


def _tekst_kwoty(kwota: Decimal | None) -> str | None:
    return None if kwota is None else format(kwota, "f")

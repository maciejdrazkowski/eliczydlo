"""Propozycja faktury dla stałego klienta: dane z jego ostatniej faktury, bez zgadywania.

Ostatnia faktura daje pozycje, termin i adres. Znaczniki JST, GV, GTU i TP idą do osobnego pola
`do_potwierdzenia`: widać w nich poprzednią odpowiedź, ale formularz jej nie zaznacza. Kopiowanie
cudzej odpowiedzi do nowej faktury byłoby zgadywaniem."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from eliczydlo.faktury.odtworz import odtworz_z_bazy

#: Statusy faktury, które wyszły z programu albo czekają na dosłanie do KSeF (tak jak w numeracji sprzedaży).
_STATUSY_WYSTAWIONE = ("wyslana", "przyjeta", "offline")
#: Ile stałych klientów pokazuje lista do wyboru.
_MAKS_STALYCH_KLIENTOW = 20


@dataclass(frozen=True)
class StalyKlient:
    nip: str
    nazwa: str
    #: Numer ostatniej wystawionej faktury tego nabywcy.
    ostatnia_faktura: str
    #: Data wystawienia tej faktury.
    data: date


@dataclass(frozen=True)
class PozycjaPropozycji:
    """Wiersz pozycji tak, jak wpisuje go formularz (napisy; `zalacznik_15` to pole wyboru)."""

    nazwa: str
    ilosc: str
    jm: str
    cena_netto: str
    stawka_vat: str
    zalacznik_15: bool
    #: Rodzaj z załącznika 15 tak jak w formularzu: „towar”, „usluga” albo „” (pozycja spoza załącznika).
    towar_zal15: str


@dataclass(frozen=True)
class PropozycjaFaktury:
    nabywca_nip: str
    #: Dzień, na który przygotowano fakturę (data sprzedaży w formularzu).
    data_sprzedazy: date
    miejsce_wystawienia: str
    sprzedawca_adres_l1: str
    sprzedawca_adres_l2: str
    usluga_budowlana: bool
    #: Liczba dni od wystawienia do terminu płatności z faktury źródłowej; `None`, gdy ta faktura terminu nie miała.
    dni_terminu: int | None
    #: Pusta krotka, gdy waluta inna niż PLN albo faktura w OSS: taką fakturę wpisuje się od nowa.
    pozycje: tuple[PozycjaPropozycji, ...]
    #: `(znacznik, odpowiedź)` dla GTU, TP, JST, GV i znaczników usług z faktury źródłowej. Formularz ich nie zaznacza.
    do_potwierdzenia: tuple[tuple[str, str], ...]
    #: Skąd pochodzi propozycja, np. „jak w FV/2026/3 z 25.08.2026”.
    zrodlo_tekst: str
    #: Czy faktura źródłowa ma korektę: pozycje i kwoty mogą być wtedy sprzed korekty.
    ma_korekte: bool


def stali_klienci(conn: sqlite3.Connection, *, szukaj: str = "") -> tuple[StalyKlient, ...]:
    """Nabywcy z wystawionymi fakturami FV, najnowsza pierwsza, co najwyżej 20. Jeden wiersz na NIP:
    ostatnia faktura tego nabywcy. `szukaj` dopasowuje się do NIP-u albo nazwy."""
    # Nabywca bez NIP (`brak_id`) ma pusty NIP i nie jest stałym klientem: wszyscy tacy łączyliby się w jeden wiersz.
    warunki = [
        "seria = 'FV'",
        "nabywca_nip <> ''",
        f"status IN ({', '.join('?' * len(_STATUSY_WYSTAWIONE))})",
        "data_wystawienia IS NOT NULL",
    ]
    parametry: list[object] = list(_STATUSY_WYSTAWIONE)
    fraza = szukaj.strip()
    if fraza:
        warunki.append("(nabywca_nip LIKE ? OR nabywca_nazwa LIKE ?)")
        parametry.extend((f"%{fraza}%", f"%{fraza}%"))
    wiersze = conn.execute(
        "SELECT nabywca_nip, nabywca_nazwa, numer, data_wystawienia FROM faktura_sprzedazy "
        f"WHERE {' AND '.join(warunki)} ORDER BY data_wystawienia DESC, id DESC",
        parametry,
    ).fetchall()
    widziane: set[str] = set()
    wynik: list[StalyKlient] = []
    for nip, nazwa, numer, data_wystawienia in wiersze:
        if nip in widziane:
            continue
        widziane.add(nip)
        wynik.append(StalyKlient(nip=nip, nazwa=nazwa, ostatnia_faktura=numer, data=date.fromisoformat(data_wystawienia)))
        if len(wynik) == _MAKS_STALYCH_KLIENTOW:
            break
    return tuple(wynik)


def propozycja_dla_nabywcy(conn: sqlite3.Connection, nip: str, dzien: date) -> PropozycjaFaktury | None:
    """Propozycja z ostatniej wystawionej faktury FV tego nabywcy. `None`, gdy nabywca nie ma takiej faktury
    albo nabywca nie ma NIP (konsument `brak_id`, bo wtedy nie ma czego łączyć z poprzednią fakturą).

    Pozycje, termin i adres sprzedawcy biorą się z XML tej faktury (`odtworz_z_bazy`). Brak terminu w niej
    daje `dni_terminu` równe `None`, a nie dzisiejszą datę."""
    if not nip:
        return None
    wiersz = conn.execute(
        "SELECT id, numer, data_wystawienia, gtu, tp FROM faktura_sprzedazy "
        f"WHERE nabywca_nip = ? AND seria = 'FV' AND status IN ({', '.join('?' * len(_STATUSY_WYSTAWIONE))}) "
        "AND data_wystawienia IS NOT NULL ORDER BY data_wystawienia DESC, id DESC LIMIT 1",
        (nip, *_STATUSY_WYSTAWIONE),
    ).fetchone()
    if wiersz is None:
        return None
    faktura_id, numer, data_wystawienia, gtu, tp = wiersz[0], wiersz[1], wiersz[2], wiersz[3], wiersz[4]
    dane = odtworz_z_bazy(conn, faktura_id)
    korekta = conn.execute(
        f"SELECT 1 FROM faktura_sprzedazy WHERE koryguje_fakture_id = ? AND status IN ({', '.join('?' * len(_STATUSY_WYSTAWIONE))}) LIMIT 1",
        (faktura_id, *_STATUSY_WYSTAWIONE),
    ).fetchone()

    pozycje: tuple[PozycjaPropozycji, ...] = ()
    if dane.waluta == "PLN" and not any(p.oss is not None for p in dane.pozycje):
        # Liczby w zapisie formularza: przecinek, pełna precyzja (cena 0,1234 nie może wrócić jako 0,12).
        pozycje = tuple(
            PozycjaPropozycji(
                nazwa=p.nazwa,
                ilosc=format(p.ilosc.normalize(), "f").replace(".", ","),
                jm=p.jm,
                cena_netto=format(p.cena_netto, "f").replace(".", ","),
                stawka_vat=p.stawka_vat,
                zalacznik_15=p.zalacznik_15,
                towar_zal15="" if p.towar_zal15 is None else ("towar" if p.towar_zal15 else "usluga"),
            )
            for p in dane.pozycje
        )

    kody_gtu = sorted(kod for kod in (gtu or "").split(",") if kod)
    zrodlo = f"jak w {numer} z {date.fromisoformat(str(data_wystawienia)):%d.%m.%Y}"
    if korekta is not None:
        zrodlo += ", ma korektę: pozycje mogą być sprzed korekty"
    return PropozycjaFaktury(
        nabywca_nip=nip,
        data_sprzedazy=dzien,
        miejsce_wystawienia=dane.miejsce_wystawienia,
        sprzedawca_adres_l1=dane.sprzedawca.adres_l1,
        sprzedawca_adres_l2=dane.sprzedawca.adres_l2,
        usluga_budowlana=dane.usluga_budowlana,
        dni_terminu=None if dane.termin_platnosci is None else (dane.termin_platnosci - dane.data_wystawienia).days,
        pozycje=pozycje,
        do_potwierdzenia=(
            ("GTU", ", ".join(kody_gtu) if kody_gtu else "brak"),
            ("TP", _tak_nie(tp)),
            ("JST", _odpowiedz(dane.jst)),
            ("GV", _odpowiedz(dane.gv)),
            ("art. 19a ust. 5 pkt 4", _tak_nie(dane.usluga_art19a_5pkt4)),
            ("art. 19a ust. 3 i 4", _tak_nie(dane.usluga_art19a_ust3_4)),
            ("okresowa", _tak_nie(dane.usluga_okresowa)),
        ),
        zrodlo_tekst=zrodlo,
        ma_korekte=korekta is not None,
    )


def _tak_nie(wartosc: bool | int | None) -> str:
    return "tak" if wartosc else "nie"


def _odpowiedz(znacznik: bool | None) -> str:
    if znacznik is None:
        return "brak odpowiedzi"
    return _tak_nie(znacznik)


def opis_propozycji(propozycja: PropozycjaFaktury) -> str:
    """Wydruk propozycji dla CLI: linie w kolejności formularza. Liczy tylko to, co dostało z propozycji."""
    linie = [f"Propozycja {propozycja.zrodlo_tekst}, nabywca NIP {propozycja.nabywca_nip}."]
    if propozycja.pozycje:
        linie.extend(
            f"  {p.nazwa}: {p.ilosc} {p.jm} po {p.cena_netto} netto, VAT {p.stawka_vat}"
            + (f" (załącznik 15, {p.towar_zal15 or 'rodzaj nieustalony'})" if p.zalacznik_15 else "")
            for p in propozycja.pozycje
        )
    else:
        linie.append("  Bez pozycji: wpisz pozycje w formularzu od nowa.")
    if propozycja.dni_terminu is None:
        linie.append("  Termin płatności: brak w źródle, wpisz go ręcznie.")
    else:
        linie.append(f"  Termin płatności: {propozycja.dni_terminu} dni od wystawienia.")
    linie.append(f"  Miejsce wystawienia: {propozycja.miejsce_wystawienia}.")
    linie.append(f"  Sprzedawca: {propozycja.sprzedawca_adres_l1}, {propozycja.sprzedawca_adres_l2}.")
    linie.append(f"  Usługa budowlana: {_tak_nie(propozycja.usluga_budowlana)}.")
    linie.append("  Do potwierdzenia, nie wpisano do formularza:")
    linie.extend(f"    {znacznik}: {odpowiedz}" for znacznik, odpowiedz in propozycja.do_potwierdzenia)
    return "\n".join(linie)

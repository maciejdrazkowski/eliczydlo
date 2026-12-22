"""Dane zeznania PIT-36(32) za rok, które wpisuje człowiek: adres zamieszkania
podatnika, stan cywilny do progu ulgi na dzieci, małżonek we wspólnym rozliczeniu
albo dochód i składki małżonka rozliczającego się osobno (tabela
`zeznanie_pit36_dane`, migracje 0120, 0253, 0275, 0373, 0374). Program nie zgaduje
tych danych; brak wiersza za rok to odmowa zeznania, a nie wartość domyślna.

Kwoty małżonka są w groszach (przychód, koszty, składki, dochód osobny) i w pełnych
złotych (zaliczka pobrana przez płatnika), jak w PIT-11 i w pozycjach wzoru."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki.pit36_xml import AdresPolski, DaneMalzonkaP36, DochodMalzonkaOsobnoP36

_GROSZ = Decimal("0.01")


@dataclass(frozen=True)
class DanePitZeznania:
    adres: AdresPolski
    malzonek: DaneMalzonkaP36 | None
    #: Stan cywilny za rok (`STANY_CYWILNE`) albo `None`, gdy nie wpisano.
    stan_cywilny: str | None = None
    #: Dochód małżonka rozliczającego się osobno, albo `None`.
    malzonek_osobno: DochodMalzonkaOsobnoP36 | None = None


def wczytaj(conn: sqlite3.Connection, rok: int) -> DanePitZeznania:
    """Dane za `rok`; brak wiersza odmawia z kodem, bez zgadywania adresu."""
    wiersz = conn.execute(
        "SELECT wojewodztwo, powiat, gmina, miejscowosc, kod_pocztowy, ulica, nr_domu, nr_lokalu, "
        "malzonek_identyfikator, malzonek_imie, malzonek_nazwisko, malzonek_data_urodzenia, "
        "malzonek_przychod_grosze, malzonek_koszty_grosze, malzonek_zaliczka_zl, malzonek_rodzaj_identyfikatora, "
        "malzonek_skladki_spoleczne_grosze, malzonek_sposob_zaliczek, stan_cywilny, "
        "malzonek_osobno_dochod_grosze, malzonek_osobno_skladki_grosze "
        "FROM zeznanie_pit36_dane WHERE rok = ?",
        (rok,),
    ).fetchone()
    if wiersz is None:
        raise PodatkiError(
            f"Brak danych zeznania PIT-36 za {rok}: adresu zamieszkania (i małżonka przy wspólnym "
            "rozliczeniu) nie ma w bazie. Wpisz je w danych zeznania PIT-36 na ekranie Podatki (sekcja PIT-36).",
            kod="podatki.pit36_brak_danych",
        )
    adres = AdresPolski(
        wojewodztwo=wiersz[0],
        powiat=wiersz[1],
        gmina=wiersz[2],
        miejscowosc=wiersz[3],
        kod_pocztowy=wiersz[4],
        ulica=wiersz[5],
        nr_domu=wiersz[6],
        nr_lokalu=wiersz[7],
    )
    malzonek = None
    if wiersz[8] is not None:
        if wiersz[15] not in ("nip", "pesel"):
            raise PodatkiError(
                f"Identyfikator małżonka w zeznaniu za {rok} nie ma rodzaju (NIP to 10 cyfr, PESEL 11). "
                "Program nie zgaduje, który to jest: wpisz dane małżonka ponownie na ekranie Podatki (PIT-36).",
                kod="podatki.pit36_malzonek_rodzaj",
            )
        malzonek = DaneMalzonkaP36(
            identyfikator=wiersz[8],
            rodzaj_identyfikatora=wiersz[15],
            imie=wiersz[9],
            nazwisko=wiersz[10],
            data_urodzenia=date.fromisoformat(wiersz[11]),
            przychod=(Decimal(wiersz[12]) / 100).quantize(_GROSZ),
            koszty=(Decimal(wiersz[13]) / 100).quantize(_GROSZ),
            zaliczka_pobrana=Decimal(wiersz[14]),
            skladki_spoleczne=None if wiersz[16] is None else (Decimal(wiersz[16]) / 100).quantize(_GROSZ),
            sposob_zaliczek=wiersz[17],
        )
    return DanePitZeznania(
        adres=adres,
        malzonek=malzonek,
        stan_cywilny=wiersz[18],
        malzonek_osobno=_osobno_z_groszy(wiersz[19], wiersz[20]),
    )


def _osobno_z_groszy(dochod: int | None, skladki: int | None) -> DochodMalzonkaOsobnoP36 | None:
    """Dochód i składki małżonka osobno z groszy w bazie. Tylko jedno z dwóch pól to wpis, którego
    program nie zgaduje, więc odmowa, a nie zapis połowy."""
    if dochod is None and skladki is None:
        return None
    if dochod is None or skladki is None:
        raise PodatkiError(
            "Dochód i składki małżonka rozliczającego się osobno są zapisane niepełnie. Wpisz oba "
            "poleceniem `podatki pit36-dane ustaw --malzonek-osobno-dochod --malzonek-osobno-skladki-spoleczne`.",
            kod="podatki.pit36_malzonek_osobno_niepelny",
        )
    return DochodMalzonkaOsobnoP36(
        dochod=(Decimal(dochod) / 100).quantize(_GROSZ),
        skladki_spoleczne=(Decimal(skladki) / 100).quantize(_GROSZ),
    )


def jest_malzonek(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy dane zeznania za `rok` wskazują małżonka: do wspólnego rozliczenia albo z dochodem osobno. Brak wiersza to brak
    małżonka. Adres i reszta danych zeznania nie są do tej odpowiedzi potrzebne, więc ich brak nie jest odmową."""
    wiersz = conn.execute(
        "SELECT 1 FROM zeznanie_pit36_dane WHERE rok = ? AND (malzonek_identyfikator IS NOT NULL "
        "OR malzonek_osobno_dochod_grosze IS NOT NULL OR malzonek_osobno_skladki_grosze IS NOT NULL)",
        (rok,),
    ).fetchone()
    return wiersz is not None


def zapisany_sposob_malzonka(conn: sqlite3.Connection, rok: int) -> str | None:
    """Sposób zaliczek małżonka zapisany za `rok`; brak wiersza albo wpisu to `None`. Czysty odczyt:
    zapis danych bez tego pola zostawia wartość wpisaną wcześniej, a nie zgaduje nowej."""
    wiersz = conn.execute(
        "SELECT malzonek_sposob_zaliczek FROM zeznanie_pit36_dane WHERE rok = ?", (rok,)
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def zapisany_rozliczenie(
    conn: sqlite3.Connection, rok: int
) -> tuple[str | None, DochodMalzonkaOsobnoP36 | None]:
    """Stan cywilny i dochód małżonka osobno zapisane za `rok`; brak wiersza to dwa `None`. Czysty odczyt:
    zapis danych bez tych pól zostawia wartość wpisaną wcześniej, a nie zgaduje nowej."""
    wiersz = conn.execute(
        "SELECT stan_cywilny, malzonek_osobno_dochod_grosze, malzonek_osobno_skladki_grosze "
        "FROM zeznanie_pit36_dane WHERE rok = ?",
        (rok,),
    ).fetchone()
    if wiersz is None:
        return None, None
    return wiersz[0], _osobno_z_groszy(wiersz[1], wiersz[2])


def zapisz_rozliczenie(
    conn: sqlite3.Connection,
    rok: int,
    *,
    stan_cywilny: str | None,
    malzonek_osobno: DochodMalzonkaOsobnoP36 | None,
) -> None:
    """Zapisuje stan cywilny i dochód małżonka osobno za `rok`. To UPDATE, więc wiersz za `rok` musi
    już istnieć (najpierw `zapisz` z adresem). `zapisz` tych pól nie rusza, a `None` tutaj kasuje wpis."""
    m = malzonek_osobno
    kursor = conn.execute(
        "UPDATE zeznanie_pit36_dane SET stan_cywilny = ?, malzonek_osobno_dochod_grosze = ?, "
        "malzonek_osobno_skladki_grosze = ? WHERE rok = ?",
        (
            stan_cywilny,
            None if m is None else int((m.dochod / _GROSZ).to_integral_value()),
            None if m is None else int((m.skladki_spoleczne / _GROSZ).to_integral_value()),
            rok,
        ),
    )
    if kursor.rowcount != 1:
        raise PodatkiError(
            f"Brak wiersza zeznania PIT-36 za {rok}, więc stanu cywilnego nie zapisano.",
            kod="podatki.pit36_brak_danych",
        )


def zapisz(conn: sqlite3.Connection, rok: int, dane: DanePitZeznania) -> None:
    """Zastępuje wiersz za `rok` (adres i małżonka). Walidacja (format kodu, kwoty) jest w module
    domenowym przed zapisem, bo tabela pilnuje tylko kształtu. Stanu cywilnego i małżonka osobno nie rusza:
    zapisuje je `zapisz_rozliczenie`."""
    m = dane.malzonek
    conn.execute(
        "INSERT INTO zeznanie_pit36_dane (rok, wojewodztwo, powiat, gmina, miejscowosc, kod_pocztowy, "
        "ulica, nr_domu, nr_lokalu, malzonek_identyfikator, malzonek_imie, malzonek_nazwisko, "
        "malzonek_data_urodzenia, malzonek_przychod_grosze, malzonek_koszty_grosze, malzonek_zaliczka_zl, "
        "malzonek_rodzaj_identyfikatora, malzonek_skladki_spoleczne_grosze, malzonek_sposob_zaliczek) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (rok) DO UPDATE SET "
        "wojewodztwo = excluded.wojewodztwo, powiat = excluded.powiat, gmina = excluded.gmina, "
        "miejscowosc = excluded.miejscowosc, kod_pocztowy = excluded.kod_pocztowy, "
        "ulica = excluded.ulica, nr_domu = excluded.nr_domu, nr_lokalu = excluded.nr_lokalu, "
        "malzonek_identyfikator = excluded.malzonek_identyfikator, malzonek_imie = excluded.malzonek_imie, "
        "malzonek_rodzaj_identyfikatora = excluded.malzonek_rodzaj_identyfikatora, "
        "malzonek_nazwisko = excluded.malzonek_nazwisko, "
        "malzonek_data_urodzenia = excluded.malzonek_data_urodzenia, "
        "malzonek_przychod_grosze = excluded.malzonek_przychod_grosze, "
        "malzonek_koszty_grosze = excluded.malzonek_koszty_grosze, "
        "malzonek_zaliczka_zl = excluded.malzonek_zaliczka_zl, "
        "malzonek_skladki_spoleczne_grosze = excluded.malzonek_skladki_spoleczne_grosze, "
        "malzonek_sposob_zaliczek = excluded.malzonek_sposob_zaliczek, "
        "wpisano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
        (
            rok,
            dane.adres.wojewodztwo,
            dane.adres.powiat,
            dane.adres.gmina,
            dane.adres.miejscowosc,
            dane.adres.kod_pocztowy,
            dane.adres.ulica,
            dane.adres.nr_domu,
            dane.adres.nr_lokalu,
            m.identyfikator if m else None,
            m.imie if m else None,
            m.nazwisko if m else None,
            m.data_urodzenia.isoformat() if m else None,
            int((m.przychod / _GROSZ).to_integral_value()) if m else None,
            int((m.koszty / _GROSZ).to_integral_value()) if m else None,
            int(m.zaliczka_pobrana) if m else None,
            m.rodzaj_identyfikatora if m else None,
            int((m.skladki_spoleczne / _GROSZ).to_integral_value())
            if m and m.skladki_spoleczne is not None
            else None,
            m.sposob_zaliczek if m else None,
        ),
    )

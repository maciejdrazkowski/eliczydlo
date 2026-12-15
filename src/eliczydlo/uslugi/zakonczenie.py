"""Zako\u0144czenie dzia\u0142alno\u015bci JDG: data, spis z natury na ten dzie\u0144, wykaz sk\u0142adnik\u00f3w majątku
i zdarzenia, kt\u00f3re z niej wynikaj\u0105 (ZWUA, wycena spisu, ostatnia zaliczka, VAT).

Dat\u0119 zako\u0144czenia czyta `Konfiguracja.data_zakonczenia` z `config.toml [dzialalnosc]`. Ta funkcja
jej NIE zapisuje do pliku: wzorem `uslugi.ustawienia.zapisz_dane_firmy` zostawia \u015blad w dzienniku
zdarze\u0144 i zwraca tekst do r\u0119cznego wklejenia. Dop\u00f3ki tekst nie trafi do configu, program
traktuje dzia\u0142alno\u015b\u0107 jako trwaj\u0105c\u0105, a \u015blad w dzienniku jest dowodem zg\u0142oszenia, nie stanem
programu.

Spis z natury i wykaz licz\u0105 si\u0119 z danych w bazie. Brak stawki VAT przy pozycji spisu to odmowa, nie
warto\u015b\u0107 domy\u015blna (reguła 5)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi.kpir import wymagaj_kpir
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zus.kedu import termin_wyrejestrowania

#: Pierwszy rok, od którego VAT-Z zastępuje wniosek o wykreślenie z CEIDG (DU/2026/1270, art. 96
#: ust. 6a i 6b ustawy o VAT).
ROK_WNIOSEK_CEIDG_ZAMIAST_VAT_Z = 2027


@dataclass(frozen=True)
class WynikZakonczenia:
    data_zakonczenia: date
    #: Blok do wklejenia do config.toml; program go nie zapisuje sam.
    do_recznego_wklejenia: str
    #: Co z dnia zako\u0144czenia wynika (terminy, zaliczki, VAT). Tekst gotowy dla ekranu i CLI.
    konsekwencje: tuple[str, ...]
    dziennik_id: int


@dataclass(frozen=True)
class PozycjaSpisu:
    """Pozycja spisu z natury dnia zako\u0144czenia. `stawka_vat` obowi\u0105zkowa przy ka\u017cdej pozycji."""

    nazwa: str
    ilosc: Decimal
    jm: str
    cena_jednostkowa: Decimal
    stawka_vat: str | None

    def do_modelu(self) -> kpir_model.PozycjaRemanentu:
        return kpir_model.PozycjaRemanentu(
            nazwa=self.nazwa,
            ilosc=self.ilosc,
            jm=self.jm,
            cena_jednostkowa=self.cena_jednostkowa,
            stawka_vat=self.stawka_vat,
        )


@dataclass(frozen=True)
class WynikSpisu:
    remanent_id: int
    rok: int
    dzien: date
    wartosc: Decimal
    podatek_vat: Decimal


def _wymagaj_zakonczenia(cfg: Konfiguracja) -> date:
    koniec = cfg.data_zakonczenia
    if koniec is None:
        raise KonfiguracjaError(
            "Brak [dzialalnosc] data_zakonczenia w config.toml: działalność trwa. Najpierw wpisz "
            "zakończenie: `python -m eliczydlo dzialalnosc zakonczenie --data RRRR-MM-DD`.",
            kod="konfiguracja.brak_data_zakonczenia",
        )
    return koniec


def konsekwencje_zakonczenia(koniec: date) -> tuple[str, ...]:
    """Zdania o tym, co z dnia `koniec` wynika. Terminy liczy terminarz, nie ten tekst."""
    zwua, _ = termin_wyrejestrowania(koniec, "ZWUA")
    wycena = koniec + timedelta(days=terminarz_model.DNI_NA_WYCENE_SPISU)
    rok_zaliczki, miesiac_zaliczki = (koniec.year + 1, 1) if koniec.month == 12 else (koniec.year, koniec.month + 1)
    zaliczka = terminarz_model.przesun_na_dzien_roboczy(
        date(rok_zaliczki, miesiac_zaliczki, terminarz_model.REGULA_ZALICZKA_PIT[0])
    )
    pit_termin = terminarz_model.przesun_na_dzien_roboczy(date(koniec.year + 1, 4, 30))
    zdania = [
        f"Spis z natury na dzień {koniec.isoformat()}: remanent końcowy z pozycjami i stawkami VAT "
        "(`python -m eliczydlo kpir remanent-zakonczenia`).",
        f"ZWUA (wyrejestrowanie z ubezpieczeń) do {zwua.isoformat()}: ostatni dzień tytułu {koniec.isoformat()}.",
        f"Wycena spisu z natury do {wycena.isoformat()}.",
        f"Zaliczka PIT za {koniec.year}-{koniec.month:02d} do {zaliczka.isoformat()} zostaje; "
        "za kolejne miesiące zaliczki nie ma.",
        f"PIT-36L i JPK_PKPiR za rok zakończenia do {pit_termin.isoformat()} (ustawowo 30 kwietnia).",
    ]
    if koniec.year >= ROK_WNIOSEK_CEIDG_ZAMIAST_VAT_Z:
        zdania.append(
            "VAT-Z nie składa się: od 1.01.2027 podstawą wykreślenia z rejestru VAT jest wniosek "
            "o wykreślenie z CEIDG (art. 96 ust. 6a i 6b ustawy o VAT, DU/2026/1270)."
        )
    return tuple(zdania)


def zapisz_zakonczenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    data_zakonczenia: date,
    *,
    kontekst: Kontekst,
) -> WynikZakonczenia:
    """Zapisuje w dzienniku datę zakończenia i zwraca blok do wklejenia do config.toml.

    Odmawia, gdy działalność nie jest JDG (spółka ma inne zakończenie), gdy data wypada przed
    rozpoczęciem, albo gdy config już ją ma: druga data to decyzja, której program nie podejmuje."""
    wymagaj_kpir(cfg)
    if cfg.data_zakonczenia is not None:
        raise KonfiguracjaError(
            f"config.toml ma już data_zakonczenia = {cfg.data_zakonczenia.isoformat()}. "
            "Zmiana zakończenia wymaga ręcznej edycji configu.",
            kod="konfiguracja.data_zakonczenia_juz_jest",
        )
    if data_zakonczenia < cfg.data_rozpoczecia:
        raise NieprawidloweDaneError(
            f"Data zakończenia {data_zakonczenia.isoformat()} wypada przed rozpoczęciem działalności "
            f"({cfg.data_rozpoczecia.isoformat()}).",
            kod="zakonczenie.data_przed_startem",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            wpis_id = dziennik.zapisz(
                conn,
                "dzialalnosc_zakonczenie",
                "dzialalnosc",
                dane_po={"data_zakonczenia": data_zakonczenia.isoformat()},
            )
    return WynikZakonczenia(
        data_zakonczenia=data_zakonczenia,
        do_recznego_wklejenia=f'[dzialalnosc]\ndata_zakonczenia = "{data_zakonczenia.isoformat()}"',
        konsekwencje=konsekwencje_zakonczenia(data_zakonczenia),
        dziennik_id=wpis_id,
    )


def zapisz_spis_zakonczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycje: list[PozycjaSpisu],
    *,
    kontekst: Kontekst,
) -> WynikSpisu:
    """Remanent końcowy na dzień zakończenia: wartość to suma pozycji (nie wpisana z zewnątrz),
    a każda pozycja niesie stawkę VAT. Zapis przechodzi przez `kpir.zamkniecie_roku`, więc obowiązują
    tam te same odmowy co przy spisie na 31.12."""
    wymagaj_kpir(cfg)
    koniec = _wymagaj_zakonczenia(cfg)
    modele = [p.do_modelu() for p in pozycje]
    wartosc = sum((m.wartosc for m in modele), Decimal("0"))
    with operacja(conn, kontekst):
        remanent_id = kpir_zamkniecie_roku.zapisz_remanent_koncowy(
            conn,
            koniec.year,
            koniec,
            wartosc,
            pozycje=modele,
            dzien_zakonczenia=koniec,
        )
    return WynikSpisu(
        remanent_id=remanent_id,
        rok=koniec.year,
        dzien=koniec,
        wartosc=wartosc,
        podatek_vat=sum((m.podatek_vat for m in modele), Decimal("0")),
    )


def wykaz_skladnikow(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[kpir_srodki_trwale.WierszWykazu, ...]:
    """Wykaz składników majątku na dzień zakończenia (art. 24 ust. 3a ustawy o PIT). Czysty odczyt."""
    wymagaj_kpir(cfg)
    return kpir_srodki_trwale.wykaz_skladnikow_na_dzien(conn, _wymagaj_zakonczenia(cfg))

"""Zakończenie działalności JDG: data, spis z natury na ten dzień, wykaz składników majątku
i zdarzenia, które z niej wynikają (ZWUA, wycena spisu, ostatnia zaliczka, VAT).

Datę zakończenia czyta `Konfiguracja.data_zakonczenia` z `config.toml [dzialalnosc]`. Ta funkcja
jej NIE zapisuje do pliku: zostawia ślad w dzienniku zdarzeń i zwraca tekst do ręcznego wklejenia.
Dopóki tekst nie trafi do configu, program traktuje działalność jako trwającą, a ślad w dzienniku
jest dowodem zgłoszenia, nie stanem programu.

Spis z natury i wykaz liczą się z danych w bazie. Brak stawki VAT przy pozycji spisu to odmowa, nie
wartość domyślna (reguła 5)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import zaliczki_sposob
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi.kpir import wymagaj_kpir, wymagaj_ksiege_podatkowej
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zus.kedu import termin_wyrejestrowania

#: Pierwszy rok, od którego VAT-Z zastępuje wniosek o wykreślenie z CEIDG (DU/2026/1270, art. 96
#: ust. 6a i 6b ustawy o VAT).
ROK_WNIOSEK_CEIDG_ZAMIAST_VAT_Z = 2027


@dataclass(frozen=True)
class WynikZakonczenia:
    data_zakonczenia: date
    #: Linia do wklejenia w sekcji [dzialalnosc] config.toml; program jej nie zapisuje sam.
    do_recznego_wklejenia: str
    #: Co z dnia zakończenia wynika (terminy, zaliczki, VAT). Tekst gotowy dla ekranu i CLI.
    konsekwencje: tuple[str, ...]
    dziennik_id: int


@dataclass(frozen=True)
class StanZakonczenia:
    """Odczyt bez zapisu: data z configu i to, co z niej wynika. `None`, gdy działalność trwa."""

    data_zakonczenia: date | None
    konsekwencje: tuple[str, ...]
    #: Czy zakończenie niesie wykaz składników (art. 24 ust. 3a ustawy o PIT): JDG i spółka cywilna.
    wykaz_dotyczy: bool
    #: Czy wykaz spółki cywilnej wymaga kwoty wypłaconej wspólnikom, której program nie zna.
    wymaga_kwoty_wspolnikom: bool
    #: Spółka cywilna nie płaci PIT, więc `zapisz_zakonczenie` ją odmawia. Datę zakończenia wpisuje się do configu.
    spolka_cywilna: bool


@dataclass(frozen=True)
class WykazZakonczenia:
    """Wykaz składników majątku na dzień zakończenia (art. 24 ust. 3a ustawy o PIT)."""

    skladniki: tuple[kpir_srodki_trwale.WierszWykazu, ...]
    #: Środki pieniężne wypłacone wspólnikom na dzień zakończenia: tylko spółka cywilna, `None` dla JDG.
    wyplacone_wspolnikom: Decimal | None

    @property
    def wyplacone_wspolnikom_zl(self) -> str | None:
        if self.wyplacone_wspolnikom is None:
            return None
        return f"{formatuj_kwote(self.wyplacone_wspolnikom)} zł"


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
        # Zapis daty zakończenia jest tylko dla JDG (`zapisz_zakonczenie`), więc spółce cywilnej podpowiedź
        # z tą komendą byłaby odmową. Jej datę wpisuje się do configu ręcznie.
        wskazowka = (
            "Najpierw wpisz zakończenie: `python -m eliczydlo dzialalnosc zakonczenie --data RRRR-MM-DD`."
            if uslugi_kpir.placi_pit_osoby_fizycznej(cfg)
            else "Spółka cywilna wpisuje datę zakończenia do configu ręcznie, program jej nie zapisuje."
        )
        raise KonfiguracjaError(
            f"Brak [dzialalnosc] data_zakonczenia w config.toml: działalność trwa. {wskazowka}",
            kod="konfiguracja.brak_data_zakonczenia",
        )
    return koniec


def _zdanie_o_zeznaniu(cfg: Konfiguracja, conn: sqlite3.Connection, koniec: date, termin: date) -> str:
    """Zeznanie roczne za rok zakończenia i JPK. Nazwa zeznania to forma z profilu, JPK_EWP dla ryczałtu. Bez
    profilu zdanie mówi, że forma jest nieznana."""
    rok = koniec.year
    forma = podatki_profil.forma_na_1_stycznia(conn, rok, cfg.data_rozpoczecia)
    if forma is None:
        return (
            f"Zeznanie roczne za {rok}: forma opodatkowania nieznana (brak profilu na 1.01.{rok}), program nie podaje "
            f"wzoru. JPK_PKPiR (ryczałt: JPK_EWP) za rok zakończenia do {termin.isoformat()} (ustawowo 30 kwietnia)."
        )
    jpk = "JPK_EWP" if forma == "ryczalt" else "JPK_PKPiR"
    return (
        f"{terminarz_model.opis_formy(forma).zeznanie} i {jpk} za rok zakończenia do {termin.isoformat()} "
        "(ustawowo 30 kwietnia)."
    )


def _zdanie_o_ostatniej_zaliczce(cfg: Konfiguracja, conn: sqlite3.Connection, koniec: date) -> str:
    """Ostatnia wpłata zaliczkowa. Nazwa to forma z profilu, a sposób wpłat (miesięczne albo kwartalne) też z profilu
    na miesiąc zakończenia. Kwartalna płatna jest za kwartał, w którym działalność się skończyła, do 20. dnia po jego
    końcu (art. 44 ust. 6 ustawy o PIT). Sposób zaliczek PIT przechodzi bramkę art. 22k ust. 11. Bez profilu albo przy
    odmowie bramki program nie podaje terminu."""
    okres = f"{koniec.year}-{koniec.month:02d}"
    profil = podatki_profil.na_dzien_albo_brak(conn, podatki_profil.dni_okresu(okres, cfg.data_rozpoczecia)[0])
    if profil is None:
        return (
            f"Zaliczka PIT za {okres}: forma i sposób wpłat nieznane (brak profilu na {okres}-01), program nie podaje "
            "terminu. Zapisz profil: `python -m eliczydlo podatki profil zapisz`."
        )
    nazwa = terminarz_model.opis_formy(profil.forma_opodatkowania).zaliczka
    if profil.forma_opodatkowania == "ryczalt":
        kwartalna = profil.wplaty_ryczaltu == "kwartalna"
    else:
        # Ta sama funkcja co silnik zaliczek i Skrzynka: kwartalne bez prawa do nich nie dostają terminu.
        try:
            sposob = podatki_deklaracja.sposob_zaliczek_za_okres(conn, okres, cfg.data_rozpoczecia)
        except PodatkiError as blad:
            return f"{nazwa} za {okres}: program nie podaje terminu. {blad}"
        kwartalna = sposob == zaliczki_sposob.SPOSOB_KWARTALNE
    okres_ostatni = zaliczki_sposob.miesiac_3_kwartalu(koniec) if kwartalna else okres
    ostatni_miesiac = int(okres_ostatni[5:7])
    if kwartalna:
        okres_tekst = "za " + terminarz_model.opis_kwartalu(okres_ostatni)
        koniec_tekst = "za kolejne kwartały zaliczki nie ma."
    else:
        okres_tekst = f"za {okres_ostatni}"
        koniec_tekst = "za kolejne miesiące zaliczki nie ma."
    rok_wplaty, miesiac_wplaty = (koniec.year + 1, 1) if ostatni_miesiac == 12 else (koniec.year, ostatni_miesiac + 1)
    termin = terminarz_model.przesun_na_dzien_roboczy(
        date(
            rok_wplaty,
            miesiac_wplaty,
            terminarz_model.dzien_terminu(
                terminarz_model.REGULA_ZALICZKA_PIT, date(koniec.year, ostatni_miesiac, 1)
            ),
        )
    )
    return f"{nazwa} {okres_tekst} do {termin.isoformat()} zostaje; {koniec_tekst}"


def konsekwencje_zakonczenia(cfg: Konfiguracja, conn: sqlite3.Connection, koniec: date) -> tuple[str, ...]:
    """Zdania o tym, co z dnia `koniec` wynika. Terminy liczy terminarz, nie ten tekst. Nazwy zeznania i zaliczki
    biorą się z profilu podatkowego, bez profilu zdanie mówi, że forma jest nieznana."""
    zwua = terminarz_model.przesun_na_dzien_roboczy(termin_wyrejestrowania(koniec, "ZWUA")[0])
    wycena = koniec + timedelta(days=terminarz_model.dni_na_wycene_spisu(koniec))
    pit_termin = terminarz_model.przesun_na_dzien_roboczy(date(koniec.year + 1, 4, 30))
    # Zaliczka i zeznanie PIT tylko dla osoby fizycznej; P_33 i informacja o spisie tylko przy VAT, a VAT-Z tylko przy
    # statusie czynnym albo zwolnionym (podatnik niezarejestrowany nie ma deklaracji, więc nie ma czego wykreślać).
    vat = podatki_profil.status_vat_biezacy(cfg, conn, koniec) != "niezarejestrowany"
    zdania = [
        f"Spis z natury na dzień {koniec.isoformat()}: remanent końcowy z pozycjami, ich zbiorami i stawkami VAT "
        "(`python -m eliczydlo dzialalnosc spis`).",
        f"ZWUA (wyrejestrowanie z ubezpieczeń) do {zwua.isoformat()}: ostatni dzień tytułu {koniec.isoformat()}.",
        f"Wycena spisu z natury do {wycena.isoformat()}.",
    ]
    if uslugi_kpir.placi_pit_osoby_fizycznej(cfg):
        zdania.append(_zdanie_o_ostatniej_zaliczce(cfg, conn, koniec))
        zdania.append(_zdanie_o_zeznaniu(cfg, conn, koniec, pit_termin))
    if vat:
        zdania.append(
            f"Podatek od spisu z natury wchodzi do P_33 deklaracji VAT za okres obejmujący {koniec.isoformat()} "
            "(art. 14 ust. 5 ustawy o VAT); za miesiąc to JPK_V7M, za kwartał JPK_V7K."
        )
    if vat:
        if koniec.year < ROK_WNIOSEK_CEIDG_ZAMIAST_VAT_Z:
            zdania.append(
                "Informacja o spisie (art. 14 ust. 5 zdanie drugie w brzmieniu obowiązującym do 31.12.2026) "
                "nie jest wytwarzana przez program."
            )
        if koniec.year >= ROK_WNIOSEK_CEIDG_ZAMIAST_VAT_Z:
            zdania.append(
                "Wykreślenie z rejestru VAT: od 1.01.2027 wniosek o wykreślenie z CEIDG zastępuje VAT-Z "
                "(art. 96 ust. 6a i 6b ustawy o VAT, DU/2026/1270); VAT-Z składa się tylko bez takiego wniosku."
            )
        else:
            zdania.append(
                "Wykreślenie z rejestru VAT: zgłoszenie zaprzestania, VAT-Z (art. 96 ust. 6 ustawy o VAT). "
                "Ustawa nie podaje terminu, więc program go nie liczy."
            )
    return tuple(zdania)


def stan_zakonczenia(cfg: Konfiguracja, conn: sqlite3.Connection) -> StanZakonczenia:
    """Czysty odczyt: data z configu i zdania o skutkach. Bez zapisu i bez wymagania KPiR,
    więc ekran spółki też może pokazać, że działalność nie ma daty zakończenia."""
    koniec = cfg.data_zakonczenia
    return StanZakonczenia(
        data_zakonczenia=koniec,
        konsekwencje=konsekwencje_zakonczenia(cfg, conn, koniec) if koniec is not None else (),
        wykaz_dotyczy=uslugi_kpir.wykaz_zakonczenia_dotyczy(cfg),
        wymaga_kwoty_wspolnikom=uslugi_kpir.wykaz_wymaga_kwoty_wspolnikom(cfg),
        spolka_cywilna=cfg.forma_prawna == "sp_cywilna",
    )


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
        do_recznego_wklejenia=f"data_zakonczenia = {data_zakonczenia.isoformat()}",
        konsekwencje=konsekwencje_zakonczenia(cfg, conn, data_zakonczenia),
        dziennik_id=wpis_id,
    )


def pozycje_spisu_z_wierszy(wiersze: tuple[str, ...]) -> tuple[kpir_model.PozycjaRemanentu, ...]:
    """Pozycje spisu z tekstu `NAZWA:ILOSC:JM:CENA_JEDNOSTKOWA:STAWKA_VAT:ZBIOR`, jedna w wierszu.

    `STAWKA_VAT` to 23, 8, 5, 0 albo zw, a `-` znaczy, że składnik nie ma VAT (wtedy `ZBIOR` to
    `remanent`). `ZBIOR` to `remanent`, `spis_vat` albo `oba` (`kpir.model.ZBIORY_SPISU`). Program nie
    zgaduje ani zbioru, ani stawki: brak pola to odmowa. Nazwa nie może zawierać `:`."""
    pozycje: list[kpir_model.PozycjaRemanentu] = []
    for numer, wiersz in enumerate(wiersze, start=1):
        czesci = wiersz.split(":")
        if len(czesci) != 6:
            raise NieprawidloweDaneError(
                f"Pozycja spisu nr {numer} ma zły format. Oczekiwano "
                "'NAZWA:ILOSC:JM:CENA_JEDNOSTKOWA:STAWKA_VAT:ZBIOR' (nazwa bez dwukropka); stawka to 23, 8, 5, 0, zw "
                "albo -, zbiór to remanent, spis_vat albo oba.",
                kod="zakonczenie.spis_zly_format",
            )
        nazwa, ilosc, jm, cena, stawka, zbior = (czesc.strip() for czesc in czesci)
        # Ta sama funkcja co formularz remanentu (przecinek albo kropka, bez zgadywania).
        try:
            ilosc_dec = parsuj_kwote(ilosc)
            cena_dec = parsuj_kwote(cena)
        except NieprawidloweDaneError as blad:
            raise NieprawidloweDaneError(
                f"Pozycja spisu nr {numer}: ilość {ilosc!r} i cena {cena!r} muszą być liczbami "
                f"(przecinek albo kropka). {blad}",
                kod="zakonczenie.spis_nieliczbowa",
            ) from blad
        try:
            pozycja = kpir_model.PozycjaRemanentu(
                nazwa=nazwa,
                ilosc=ilosc_dec,
                jm=jm,
                cena_jednostkowa=cena_dec,
                zbior=zbior,
                stawka_vat=None if stawka == "-" else stawka,
            )
        except ValueError as blad:
            raise NieprawidloweDaneError(
                f"Pozycja spisu nr {numer}: {blad}", kod="zakonczenie.spis_zbior_albo_stawka"
            ) from blad
        pozycje.append(pozycja)
    return tuple(pozycje)


def zapisz_spis_zakonczenia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    wiersze: tuple[str, ...],
    *,
    kontekst: Kontekst,
    spis_pusty: bool,
) -> WynikSpisu:
    """Spis z natury na dzień zakończenia z `config.toml [dzialalnosc] data_zakonczenia`."""
    return zapisz_spis_na_dzien(
        cfg, conn, _wymagaj_zakonczenia(cfg), wiersze, kontekst=kontekst, spis_pusty=spis_pusty
    )


def _sumy_z_pozycji(pozycje: tuple[kpir_model.PozycjaRemanentu, ...]) -> tuple[Decimal, Decimal]:
    # Remanent KPiR liczy tylko składniki z § 20 (zbiór remanent albo oba); spis VAT (wyposażenie) idzie tylko do P_33.
    wartosc = sum((p.wartosc for p in pozycje if p.w_remanencie), Decimal("0"))
    podatek_vat = sum((p.podatek_vat for p in pozycje), Decimal("0"))
    return wartosc, podatek_vat


def _sprawdz_zawartosc_spisu(wiersze: tuple[str, ...], spis_pusty: bool) -> None:
    """Pozycje albo jawna zgoda na spis pusty, nigdy oba naraz i nigdy brak obu. Ta sama kontrola idzie przy zapisie
    i przy podglądzie, więc okno i strona nie pokazują spisu, którego zapis by odrzucił."""
    if bool(wiersze) == spis_pusty:
        raise NieprawidloweDaneError(
            "Podaj pozycje spisu albo zaznacz spis bez towarów. Pozycje i zaznaczenie spisu pustego "
            "nie idą razem, a brak obu to pomyłka, nie spis.",
            kod="zakonczenie.spis_bez_pozycji_ani_zgody",
        )


def sumy_spisu(wiersze: tuple[str, ...], *, spis_pusty: bool) -> tuple[Decimal, Decimal]:
    """Wartość spisu do remanentu i podatek należny VAT z pozycji, tak jak liczy je zapis spisu. Czysty odczyt:
    niczego nie zapisuje. Odmowa jest ta sama co przy zapisie: brak pozycji bez zgody na spis pusty, pozycje razem
    z taką zgodą, zły format pozycji albo ilość nieliczbowa."""
    _sprawdz_zawartosc_spisu(wiersze, spis_pusty)
    return _sumy_z_pozycji(pozycje_spisu_z_wierszy(wiersze))


def zapisz_spis_na_dzien(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    koniec: date,
    wiersze: tuple[str, ...],
    *,
    kontekst: Kontekst,
    spis_pusty: bool,
) -> WynikSpisu:
    """Remanent końcowy na dzień `koniec` (zakończenie albo przekształcenie JDG): wartość to suma
    składników w remanencie (nie wpisana z zewnątrz), a składniki spisu VAT niosą stawkę. Zapis idzie przez
    `uslugi.kpir.zapisz_remanent_koncowy_i_eksportuj`, więc obowiązują tam te same odmowy i ten
    sam eksport co przy spisie na 31.12. Spis bez towarów (wartość zero) wymaga jawnego
    `spis_pusty=True`; brak pozycji bez tej zgody to pomyłka formularza, nie spis, więc odmowa."""
    # Spis z natury na dzień zakończenia ma każdy podmiot prowadzący KPiR (także spółka cywilna, art. 14 ust. 5
    # ustawy o VAT), a PIT od niego płaci JDG albo wspólnicy. Dlatego brama księgi, nie bramka JDG.
    wymagaj_ksiege_podatkowej(cfg)
    _sprawdz_zawartosc_spisu(wiersze, spis_pusty)
    pozycje = pozycje_spisu_z_wierszy(wiersze)
    wartosc, podatek_vat = _sumy_z_pozycji(pozycje)
    wynik = uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        rok=koniec.year,
        data_spisu=koniec,
        wartosc=wartosc,
        pozycje=list(pozycje),
        ze_spisu_zakonczenia=True,
    )
    return WynikSpisu(
        remanent_id=wynik.remanent_id,
        rok=koniec.year,
        dzien=koniec,
        wartosc=wartosc,
        podatek_vat=podatek_vat,
    )


def wykaz_skladnikow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, wyplacone_wspolnikom: Decimal | None = None
) -> WykazZakonczenia:
    """Wykaz składników majątku na dzień zakończenia (art. 24 ust. 3a ustawy o PIT). Czysty odczyt.

    Dotyczy JDG i spółki cywilnej. Spółka cywilna podaje kwotę wypłaconą wspólnikom, bo program jej nie zna:
    bez niej wykaz nie powstaje, a kwota dla JDG jest odmową (JDG nie ma wspólników)."""
    if not uslugi_kpir.wykaz_zakonczenia_dotyczy(cfg):
        raise KonfiguracjaError(
            "Wykaz składników (art. 24 ust. 3a ustawy o PIT) dotyczy działalności JDG i spółki cywilnej, "
            f"a forma_prawna = {cfg.forma_prawna!r} go nie ma.",
            kod="konfiguracja.wykaz_bez_pit",
        )
    if uslugi_kpir.wykaz_wymaga_kwoty_wspolnikom(cfg):
        if wyplacone_wspolnikom is None:
            raise NieprawidloweDaneError(
                "Wykaz spółki cywilnej wymaga wysokości środków pieniężnych wypłaconych wspólnikom na dzień "
                "zakończenia (art. 24 ust. 3a ustawy o PIT). Podaj ją kwotą w zł, np. `dzialalnosc wykaz "
                "--wyplacone-wspolnikom 0,00`."
            )
        if wyplacone_wspolnikom < 0:
            raise NieprawidloweDaneError("Wypłacone wspólnikom środki nie mogą być ujemne.")
    elif wyplacone_wspolnikom is not None:
        raise NieprawidloweDaneError(
            "Kwota wypłaconych wspólnikom środków dotyczy tylko spółki cywilnej; JDG nie ma wspólników."
        )
    skladniki = kpir_srodki_trwale.wykaz_skladnikow_na_dzien(conn, _wymagaj_zakonczenia(cfg))
    return WykazZakonczenia(skladniki=skladniki, wyplacone_wspolnikom=wyplacone_wspolnikom)

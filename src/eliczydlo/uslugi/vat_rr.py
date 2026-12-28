"""Faktura VAT RR (art. 116 ustawy o VAT): rolnik ryczałtowy, wystawienie faktury, zapłata i księgowanie.

JEDNA funkcja dla wiersza poleceń, okna i strony (reguła 4 `AGENTS.md`).

Wystawienie zapisuje dokument RR we własnej serii numeracji i od razu wpisuje koszt netto do KPiR
w miesiącu wystawienia (art. 22 ust. 6b PIT: dzień wystawienia to dzień poniesienia kosztu). Zwrot
w tym momencie nie jest jeszcze ani kosztem, ani podatkiem naliczonym, bo o tym decyduje zapłata
(art. 116 ust. 6).

Zapłata rozstrzyga zwrot. Jeśli wchodzi do odliczenia, rejestr VAT zakupu dostaje K_42/K_43 w miesiącu
zapłaty, także w następnym roku. Jeśli nie wchodzi, zwrot dopisuje się do KPiR w miesiącu wystawienia
(art. 23 ust. 1 pkt 43 lit. a PIT), a rejestr dostaje prawo `brak` i pusty K_42/K_43.

Koszt KPiR idzie w roku wystawienia, bo zwykła faktura potrąca koszt w roku poniesienia (art. 22 ust. 4).

Obowiązek KSeF i PEF: faktury RR wystawiamy poza KSeF, bo rolnik nie wskazał nabywcy
w KSeF (odmowa, gdy wskazał). Zamawiający publiczni odbierają faktury przez PEF, a wykonawca
nie ma obowiązku wysyłki przez platformę; tej drogi program nie ma."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import kwota_slownie, parsuj_kwote
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja
from eliczydlo.faktury import rr_pdf
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat import vat_rr as dom
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi.kpir import wymagaj_ksiege_podatkowej, wymagaj_przed_zakonczeniem
from eliczydlo.uslugi.prawo_odliczenia import data_zaplaty_nie_z_przyszlosci
from eliczydlo.uslugi.rejestr_vat import KOREKTA_JPK, KOREKTA_JPK_WYSYLKA
from eliczydlo.uslugi.wejscie import operacja

_DZIESIETNA = re.compile(r"^\d+(?:[.,]\d+)?$")


@dataclass(frozen=True)
class WynikRR:
    id: int
    numer: str
    wartosc_netto: Decimal
    kwota_zwrotu: Decimal
    wartosc_brutto: Decimal
    stawka: Decimal
    #: Koszt netto wpisany do KPiR w dniu wystawienia.
    kpir_wpis_id: int
    koszt_kpir: Decimal
    eksport: list[Path]


@dataclass(frozen=True)
class WynikZaplatyRR:
    faktura_rr_id: int
    faktura_zakupu_id: int
    numer: str
    ma_prawo_odliczenia: bool
    powod: str
    #: Okres VAT, w którym zwrot wchodzi do podatku naliczonego (miesiąc zapłaty). Bez prawa wiersz
    #: rejestru ma `brak` i pusty K_42/K_43.
    okres_vat: str
    rejestr_zakup_id: int
    #: Zwrot dopisany do KPiR w miesiącu wystawienia, gdy prawa nie ma; przy prawie `None`.
    zwrot_kpir_wpis_id: int | None
    zwrot_w_kpir: Decimal | None
    eksport: list[Path]


@dataclass(frozen=True)
class WierszRR:
    id: int
    numer: str
    rolnik_nazwa: str
    data_nabycia: str
    data_wystawienia: str
    wartosc_netto: str
    kwota_zwrotu: str
    wartosc_brutto: str
    data_zaplaty: str | None
    forma_zaplaty: str | None
    ma_prawo_odliczenia: bool | None
    powod_odliczenia: str | None
    #: Tytuł przelewu, który spełnia art. 116 ust. 6 pkt 3, podpowiadany dla faktur jeszcze nieopłaconych.
    tytul_przelewu_podpowiedz: str | None
    #: `faktura` albo `korekta` (Faktura VAT RR KOREKTA).
    rodzaj: str
    #: Numer faktury korygowanej; `None` dla faktury pierwotnej.
    numer_korygowanej: str | None
    #: Korekta po zapłacie z odliczeniem czeka na `rozlicz_korekte` (zwrot albo dopłata różnicy).
    do_rozliczenia: bool
    #: Dzień przepływu, który rozliczył korektę; `None`, dopóki nie ma rozliczenia.
    data_przeplywu: str | None


@dataclass(frozen=True)
class WierszRolnika:
    """Rolnik ryczałtowy do wyboru przy fakturze VAT RR. PESEL nie wychodzi z listy, tylko to, czy jest wpisany.

    `rachunek` to zapisany NRB (albo None, gdy go nie ma). Okno zmiany rolnika wpisuje go w pole, żeby pusty
    zapis nie kasował rachunku po cichu."""

    id: int
    nazwa: str
    nip: str | None
    pesel_podany: bool
    rachunek: str | None = None


def etykieta_rolnika(rolnik: WierszRolnika) -> str:
    """Pozycja listy rolników: numer i nazwa, a przy NIP-ie także NIP. Okno i strona pokazują ten sam napis."""
    return f"{rolnik.id}: {rolnik.nazwa}" + (f", NIP {rolnik.nip}" if rolnik.nip else "")


def _dziesietna(tekst: str, pole: str, *, zero_dozwolone: bool = False) -> Decimal:
    """Liczba z zapisu z przecinkiem albo kropką, dodatnia. Zero przyjmuje tylko korekta ilości, bo zwrot całej
    dostawy zeruje ilość (art. 116 ust. 5d pkt 2 ustawy o VAT). Wystawienie z zerową ilością nie nabywa nic."""
    czysty = tekst.strip()
    if not _DZIESIETNA.match(czysty):
        raise NieprawidloweDaneError(f"{pole}: {tekst!r} nie jest dodatnią liczbą.", kod="rr.liczba_zle_dane")
    wartosc = Decimal(czysty.replace(",", "."))
    if wartosc == 0 and not zero_dozwolone:
        raise NieprawidloweDaneError(f"{pole} musi być dodatnie.", kod="rr.liczba_zle_dane")
    return wartosc


def _cena_jednostkowa(tekst: str) -> Decimal:
    """Cena przez `core.kwoty.parsuj_kwote`, jak kwoty w całym programie: „1.000” to odmowa (tysiące czy ułamek),
    „1000,00” i „1 000” to tysiąc. Zero i wartość ujemna odmawiają jak dotąd."""
    cena = parsuj_kwote(tekst)
    if cena <= 0:
        raise NieprawidloweDaneError("cena jednostkowa musi być dodatnie.", kod="rr.liczba_zle_dane")
    return cena


def _wymagany_tekst(tekst: str, pole: str) -> str:
    czysty = tekst.strip()
    if not czysty:
        raise NieprawidloweDaneError(f"Pole {pole} jest puste.", kod="rr.pole_puste")
    return czysty


_WYJSCIE_ZAMKNIETY_MIESIAC = (
    "program sam nie przenosi kosztu na inny miesiąc. Zamknięty miesiąc KPiR otwiera się poleceniem `kpir otworz-miesiac` "
    "z powodem, dopóki rok nie jest zamknięty. Zgłoś to biuru rachunkowemu, "
    "bo korekta KPiR za zamknięty miesiąc to decyzja księgowa, nie program."
)
_WYJSCIE_ZWROT_ZAMKNIETY_MIESIAC = (
    "zapłata z tytułem przelewu z numerem i datą faktury RR daje odliczenie, a wtedy zwrot nie idzie w koszt "
    "i ten miesiąc nie jest potrzebny. Bez tytułu zwrot musi wejść w KPiR za zamknięty miesiąc, więc zgłoś to "
    "biuru rachunkowemu."
)


#: nazwa, adres, pesel, nip, rachunek, wskazany_w_ksef: kolejność jak w SELECT poniżej.
_Rolnik = tuple[str, str, str | None, str | None, str | None, int]


def _rolnik(conn: sqlite3.Connection, rolnik_id: int) -> _Rolnik:
    wiersz = conn.execute(
        "SELECT nazwa, adres, pesel, nip, rachunek, wskazany_w_ksef FROM rolnik_ryczaltowy WHERE id = ?",
        (rolnik_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma rolnika o id={rolnik_id}.", kod="rr.brak_rolnika")
    nazwa, adres, pesel, nip, rachunek, wskazany = tuple(wiersz)
    return (str(nazwa), str(adres), None if pesel is None else str(pesel), None if nip is None else str(nip), None if rachunek is None else str(rachunek), int(wskazany))


def dodaj_rolnika(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa: str,
    adres: str,
    pesel: str | None,
    nip: str | None,
    rachunek: str | None,
    data_oswiadczenia: date,
    wskazany_w_ksef: bool,
) -> int:
    """Zapisuje rolnika ryczałtowego. Art. 116 ust. 2 pkt 2 wymaga PESEL albo NIP. Rachunek jest
    opcjonalny, ale bez niego zwrot nie wchodzi do odliczenia (art. 116 ust. 6 pkt 2)."""
    nazwa_czysta = _wymagany_tekst(nazwa, "nazwa")
    adres_czysty = _wymagany_tekst(adres, "adres")
    pesel_czysty = (pesel or "").strip() or None
    nip_czysty = (nip or "").strip() or None
    if pesel_czysty is None and nip_czysty is None:
        raise NieprawidloweDaneError(
            "Rolnik musi mieć PESEL albo NIP (art. 116 ust. 2 pkt 2 ustawy o VAT).", kod="rr.rolnik_bez_identyfikatora"
        )
    if pesel_czysty is not None and (len(pesel_czysty) != 11 or not pesel_czysty.isdigit()):
        raise NieprawidloweDaneError("PESEL ma 11 cyfr.", kod="rr.rolnik_zle_dane")
    if nip_czysty is not None and (len(nip_czysty) != 10 or not nip_czysty.isdigit()):
        raise NieprawidloweDaneError("NIP ma 10 cyfr.", kod="rr.rolnik_zle_dane")
    rachunek_czysty = dom.znormalizuj_rachunek(rachunek) if rachunek is not None and rachunek.strip() else None
    with operacja(conn, kontekst), transakcja(conn):
        cursor = conn.execute(
            "INSERT INTO rolnik_ryczaltowy "
            "(nazwa, adres, pesel, nip, rachunek, data_oswiadczenia, wskazany_w_ksef) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                nazwa_czysta,
                adres_czysty,
                pesel_czysty,
                nip_czysty,
                rachunek_czysty,
                data_oswiadczenia.isoformat(),
                1 if wskazany_w_ksef else 0,
            ),
        )
        return int(cursor.lastrowid or 0)


def rachunek_do_zapisu(zapisany: str | None, wpisany: str, usun: bool) -> str | None:
    """Rachunek rolnika, który idzie do `zmien_rolnika`. Okno i strona biorą go tą samą regułą.

    Pusty wpis zostawia zapisany numer. Usunięcie wymaga osobnego wyboru (`usun`), więc pusty zapis nie kasuje
    rachunku po cichu. Wynik `None` znaczy usunięcie."""
    if usun:
        return None
    return wpisany.strip() or zapisany


def zmien_rolnika(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rolnik_id: int,
    adres: str,
    rachunek: str | None,
    wskazany_w_ksef: bool,
) -> None:
    """Zmienia dane rolnika, które nie są jego tożsamością: adres, rachunek i flagę wskazania nabywcy w KSeF.

    Nazwa i PESEL albo NIP zostają: od nich zależy, kto jest dostawcą w KPiR i w JPK. Rachunek idzie do zwrotu
    przy zapłacie, więc nowa zapłata na nowy rachunek liczy się od nowego numeru. Faktury już wystawione nie
    zmieniają się: koszt i wydruk niosą dane z chwili wystawienia, a decyzję o zwrocie zapisuje zapłata.
    Wpis w dzienniku ma stan przed i po zmianie."""
    adres_czysty = _wymagany_tekst(adres, "adres")
    rachunek_czysty = dom.znormalizuj_rachunek(rachunek) if rachunek is not None and rachunek.strip() else None
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT adres, rachunek, wskazany_w_ksef FROM rolnik_ryczaltowy WHERE id = ?", (rolnik_id,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Nie ma rolnika o id={rolnik_id}.", kod="rr.brak_rolnika")
        conn.execute(
            "UPDATE rolnik_ryczaltowy SET adres = ?, rachunek = ?, wskazany_w_ksef = ? WHERE id = ?",
            (adres_czysty, rachunek_czysty, 1 if wskazany_w_ksef else 0, rolnik_id),
        )
        dziennik.zapisz(
            conn,
            operacja="zmiana_rolnika_rr",
            encja="rolnik_ryczaltowy",
            encja_id=rolnik_id,
            dane_przed={"adres": wiersz[0], "rachunek": wiersz[1], "wskazany_w_ksef": int(wiersz[2])},
            dane_po={
                "adres": adres_czysty,
                "rachunek": rachunek_czysty,
                "wskazany_w_ksef": 1 if wskazany_w_ksef else 0,
            },
        )


def _wymagaj_vat_czynnego(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date) -> None:
    """Fakturę VAT RR wystawia podatnik zarejestrowany jako VAT czynny nabywający produkty (art. 116 ust. 1
    ustawy o VAT), więc status sprawdza się na dzień NABYCIA, a nie na dzień wystawienia. Status na ten dzień bierze
    się z profilu, a bez profilu z configu. `utrata` i `nieustalony` też odmawiają:
    program nie zgaduje, że firma jest czynna."""
    status = uslugi_zwolnienie_vat.status_vat_na_dzien(cfg, conn, dzien)
    if status != "czynny":
        raise NieprawidloweDaneError(
            f"Na {dzien.isoformat()} podmiot ma status VAT {status!r}, a faktura VAT RR wymaga VAT czynnego "
            "(art. 116 ust. 1 ustawy o VAT). Program nie wystawia faktury RR bez tego statusu.",
            kod="rr.status_vat_nie_czynny",
        )


def wystaw_fakture(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rolnik_id: int,
    data_nabycia: date,
    data_wystawienia: date,
    produkt: str,
    klasa_jakosc: str,
    jednostka: str,
    ilosc: str,
    cena: str,
    zwiazane_z_dostawa: bool | None,
    dostawa_ciagla: bool | None,
) -> WynikRR:
    """Wystawia fakturę VAT RR poza KSeF, zapisuje ją w serii RR i wpisuje koszt netto do KPiR
    w miesiącu wystawienia (art. 22 ust. 6b PIT). Zwrot i rejestr VAT rozstrzyga zapłata.

    Odmowy, zanim cokolwiek zapisze się w bazie: rolnik wskazał nabywcę w KSeF (art. 116
    ust. 3i), data wystawienia poza 7 dniem od nabycia (ust. 5b), brak stawki zwrotu na
    dzień nabycia (program nie zgaduje stawki), miesiąc wystawienia zamknięty w KPiR (koszt nie ma
    gdzie wejść). Klasa lub jakość produktu jest obowiązkowa (art. 116 ust. 2 pkt 6 ustawy o VAT);
    bez niej program odmawia, nie wpisuje domyślnej."""
    wymagaj_ksiege_podatkowej(cfg)
    if zwiazane_z_dostawa is None:
        raise NieprawidloweDaneError(
            "Wybierz, czy nabycie jest związane z dostawą opodatkowaną (art. 116 ust. 6 pkt 1 ustawy o VAT). "
            "Program nie zgaduje, bo od tego zależy odliczenie zwrotu.",
            kod="rr.zwiazane_brak_wyboru",
        )
    if dostawa_ciagla is None:
        raise NieprawidloweDaneError(
            "Wybierz, czy to dostawa ciągła dłuższa niż miesiąc (art. 116 ust. 5c ustawy o VAT). "
            "Program nie zgaduje terminu wystawienia.",
            kod="rr.dostawa_ciagla_brak_wyboru",
        )
    _wymagaj_vat_czynnego(cfg, conn, data_nabycia)
    rolnik = _rolnik(conn, rolnik_id)
    if rolnik[5] == 1:
        raise NieprawidloweDaneError(
            "Rolnik wskazał nabywcę w KSeF, więc faktura VAT RR idzie wyłącznie przez KSeF (art. 116 ust. 3i "
            "ustawy o VAT). Program nie wystawia jej poza KSeF.",
            kod="rr.rolnik_wskazany_w_ksef",
        )
    if data_wystawienia < data_nabycia:
        raise NieprawidloweDaneError("Faktura VAT RR nie może być wystawiona przed nabyciem.", kod="rr.data_wystawienia")
    termin = dom.najpozniej_wystawiona(data_nabycia, dostawa_ciagla=dostawa_ciagla)
    if data_wystawienia > termin and dostawa_ciagla:
        raise NieprawidloweDaneError(
            "Przy dostawie ciągłej faktura VAT RR wystawiana najpóźniej 7. dnia miesiąca następującego po "
            f"miesiącu dostaw, czyli do {termin.isoformat()} (art. 116 ust. 5c ustawy o VAT).",
            kod="rr.termin_wystawienia",
        )
    if data_wystawienia > termin:
        raise NieprawidloweDaneError(
            f"Faktura VAT RR wystawiana najpóźniej 7. dnia od nabycia ({data_nabycia.isoformat()}), czyli do "
            f"{termin.isoformat()} (art. 116 ust. 5b ustawy o VAT).",
            kod="rr.termin_wystawienia",
        )
    klucz = rejestr_regul.VAT_ZWROT_ROLNIK_STAWKA
    if not rejestr_regul.obowiazuje_klucz(klucz, data_nabycia):
        raise NieprawidloweDaneError(
            f"Brak stawki zryczałtowanego zwrotu na dzień nabycia {data_nabycia.isoformat()} w rejestrze reguł. "
            "Program nie zgaduje stawki.",
            kod="rr.brak_stawki",
        )
    stawka = rejestr_regul.wartosc(klucz, data_nabycia)
    ilosc_dec = _dziesietna(ilosc, "ilość")
    cena_dec = _cena_jednostkowa(cena)
    produkt_czysty = _wymagany_tekst(produkt, "produkt")
    klasa_czysta = _wymagany_tekst(klasa_jakosc, "klasa lub jakość produktu")
    jednostka_czysta = _wymagany_tekst(jednostka, "jednostka miary")
    netto = (ilosc_dec * cena_dec).quantize(dom.GROSZ, rounding=ROUND_HALF_UP)
    zwrot = dom.zwrot(netto, stawka)
    rok = data_wystawienia.year
    wymagaj_przed_zakonczeniem(cfg, conn, data_wystawienia)
    _wymagaj_miesiaca_kpir(conn, data_wystawienia, "wystawienia", wyjscie=_WYJSCIE_ZAMKNIETY_MIESIAC)
    eksport: list[Path] = []
    with operacja(conn, kontekst), transakcja(conn):
        kolejny = int(
            conn.execute(
                "SELECT COALESCE(MAX(numer_kolejny), 0) + 1 FROM faktura_rr WHERE rok = ?", (rok,)
            ).fetchone()[0]
        )
        numer = dom.numer(rok, kolejny)
        cursor = conn.execute(
            """
            INSERT INTO faktura_rr (
                rolnik_id, rok, numer_kolejny, numer, data_nabycia, data_wystawienia,
                zwiazane_z_dostawa, produkt, klasa_jakosc, jednostka, ilosc, cena_jednostkowa, wartosc_netto,
                stawka_zwrotu, kwota_zwrotu, wartosc_brutto, dostawca_nazwa, dostawca_adres
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rolnik_id,
                rok,
                kolejny,
                numer,
                data_nabycia.isoformat(),
                data_wystawienia.isoformat(),
                1 if zwiazane_z_dostawa else 0,
                produkt_czysty,
                klasa_czysta,
                jednostka_czysta,
                str(ilosc_dec),
                str(cena_dec),
                str(zwrot.netto),
                str(stawka),
                str(zwrot.kwota),
                str(zwrot.brutto),
                rolnik[0],
                rolnik[1],
            ),
        )
        faktura_id = int(cursor.lastrowid or 0)
        fz_id, ksiegowanie = _zaksieguj_netto(
            conn,
            cfg,
            faktura_rr_id=faktura_id,
            numer=numer,
            rolnik=rolnik,
            data_nabycia=data_nabycia,
            data_wystawienia=data_wystawienia,
            netto=zwrot.netto,
            zwrot=zwrot.kwota,
        )
        po_zatwierdzeniu(conn, lambda: eksport.extend(eksportuj_po_zmianie(cfg, conn, rok)))
    return WynikRR(
        id=faktura_id,
        numer=numer,
        wartosc_netto=zwrot.netto,
        kwota_zwrotu=zwrot.kwota,
        wartosc_brutto=zwrot.brutto,
        stawka=stawka,
        kpir_wpis_id=ksiegowanie.wpis_id,
        koszt_kpir=ksiegowanie.koszt_w_kpir,
        eksport=eksport,
    )


def _wymagaj_miesiaca_kpir(conn: sqlite3.Connection, data: date, co: str, *, wyjscie: str) -> None:
    """Zamknięty miesiąc KPiR nie przyjmie kosztu faktury RR, a program nie przenosi kosztu do innego
    miesiąca (art. 22 ust. 6b PIT), więc odmawia przed zapisem i mówi, co zrobić (`wyjscie`)."""
    miesiac = data.strftime("%Y-%m")
    if kpir_model.czy_miesiac_zamkniety(conn, miesiac):
        raise NieprawidloweDaneError(
            f"Miesiąc KPiR {miesiac} jest zamknięty, a koszt {co} faktury RR z {data.isoformat()} ma wejść w "
            f"ten miesiąc (art. 22 ust. 6b ustawy o PIT). CO ZROBIĆ: {wyjscie}",
            kod="rr.miesiac_zamkniety",
        )


def _zaksieguj_netto(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    *,
    faktura_rr_id: int,
    numer: str,
    rolnik: _Rolnik,
    data_nabycia: date,
    data_wystawienia: date,
    netto: Decimal,
    zwrot: Decimal,
) -> tuple[int, kpir_model.WynikKsiegowaniaFaktury]:
    """Koszt netto do KPiR w miesiącu wystawienia (art. 22 ust. 6b PIT). Wiersz `faktura_zakupu` powstaje tu,
    a `faktura_zakupu_id` w fakturze RR zostaje puste do zapłaty (CHECK z migracji 0238). Zwrot nie wchodzi
    tu w koszt: nie wiadomo jeszcze, czy będzie podatkiem naliczonym. Gdy odliczenia nie będzie, zwrot
    dopisuje `zaplac_fakture`.

    `vat_obcy_do_kosztow = 0`: KPiR czyta z tego wiersza sam netto."""
    miesiac = data_wystawienia.strftime("%Y-%m")
    cursor = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            zrodlo, kraj_dostawcy, dostawca_nr_vat, kurs_nbp, tabela_nbp,
            data_zaplaty, netto_pln, vat_obcy_pln, vat_obcy_do_kosztow,
            podatek_import_pln, data_wykonania, data_obowiazku, kurs_vat,
            tabela_vat, netto_vat_pln, usluga_zwolniona,
            prawo_do_odliczenia_importu, proporcja_odliczenia_importu
        ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PLN', '',
                  'poza_ksef', 'PL', ?, NULL, NULL,
                  NULL, ?, ?, 0,
                  NULL, ?, ?, NULL,
                  NULL, NULL, NULL,
                  NULL, NULL)
        """,
        (
            f"VATRR/{numer}",
            numer,
            rolnik[0],
            cfg.firma_nip,
            data_wystawienia.isoformat(),
            data_wystawienia.isoformat(),
            data_wystawienia.isoformat(),
            data_wystawienia.isoformat(),
            str(netto),
            str(zwrot),
            str(netto + zwrot),
            # Identyfikator rolnika z NIP-em (kol. 5 KPiR i K_4 JPK); bez NIP-u zostaje pusty, a nazwę i adres
            # niesie `rolnik_ryczaltowy` (JPK_PKPiR bierze je stamtąd, nie z cache kontrahentów).
            f"PL{rolnik[3]}" if rolnik[3] else None,
            str(netto),
            str(zwrot),
            data_nabycia.isoformat(),
            data_nabycia.isoformat(),
        ),
    )
    fz_id = int(cursor.lastrowid or 0)
    ksiegowanie = kpir_model.zaksieguj_fakture_zakupu(
        conn, fz_id, miesiac=miesiac, kolumna_kosztu="12", opis_poza_ksef="Zakup od rolnika — "
    )
    if ksiegowanie is None:
        raise RuntimeError("Księgowanie faktury RR zwróciło brak wpisu. To błąd programu, nie danych.")
    conn.execute(
        "UPDATE faktura_rr SET faktura_zakupu_wystawienia_id = ? WHERE id = ?",
        (fz_id, faktura_rr_id),
    )
    return fz_id, ksiegowanie


def zaplac_fakture(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_rr_id: int,
    data_zaplaty: date,
    forma: str,
    rachunek: str | None,
    tytul_przelewu: str | None,
    dokument_zaplaty: str | None = None,
) -> WynikZaplatyRR:
    """Zapisuje zapłatę faktury RR i rozstrzyga zwrot: rejestr VAT zakupu i, gdy odliczenia nie ma,
    zwrot w KPiR.

    Forma `przelew` wymaga numeru rachunku, na który poszła zapłata. Odliczenie wymaga też tytułu
    przelewu z numerem i datą faktury (art. 116 ust. 6 pkt 3). Brak tytułu to zapłata bez odliczenia,
    nie odmowa. Forma `gotowka` idzie też do zapłat bez rachunku i bez tytułu.

    Zapłata nie może być wcześniejsza niż dzień nabycia. Przed wystawieniem faktury odliczenie daje dokument
    zapłaty niesiony na fakturze (art. 116 ust. 6 pkt 3), bo tytułu z numerem faktury jeszcze nie ma. Okres zwrotu w rejestrze to miesiąc
    zapłaty (art. 116 ust. 6: rozliczenie za okres, w którym dokonano zapłaty). Termin zapłaty nie jest
    warunkiem, więc zapłata po kilku tygodniach nie odbiera prawa, jeśli są spełnione warunki z ust. 6.

    Koszt netto już jest w KPiR z dnia wystawienia. Zwrot bez odliczenia wchodzi w koszt w miesiącu
    wystawienia (art. 22 ust. 6b PIT), także gdy zapłata jest w następnym roku."""
    wymagaj_ksiege_podatkowej(cfg)
    data_zaplaty_nie_z_przyszlosci(data_zaplaty)
    if forma not in dom.FORMY_ZAPLATY:
        raise NieprawidloweDaneError(f"Forma zapłaty {forma!r}: dozwolone przelew albo gotowka.", kod="rr.forma_zaplaty")
    if forma == "przelew":
        if rachunek is None or not rachunek.strip():
            raise NieprawidloweDaneError("Zapłata przelewem wymaga numeru rachunku, na który poszła.", kod="rr.brak_rachunku")
        rachunek_zaplaty: str | None = dom.znormalizuj_rachunek(rachunek)
    else:
        if rachunek is not None and rachunek.strip():
            raise NieprawidloweDaneError("Zapłata gotówką nie ma rachunku. Usuń rachunek.", kod="rr.rachunek_przy_gotowce")
        if tytul_przelewu is not None and tytul_przelewu.strip():
            raise NieprawidloweDaneError("Zapłata gotówką nie ma tytułu przelewu. Usuń tytuł.", kod="rr.tytul_przy_gotowce")
        if dokument_zaplaty is not None and dokument_zaplaty.strip():
            raise NieprawidloweDaneError(
                "Zapłata gotówką nie ma dokumentu przelewu. Usuń identyfikator dokumentu zapłaty.",
                kod="rr.dokument_przy_gotowce",
            )
        rachunek_zaplaty = None
    dokument_czysty = dokument_zaplaty.strip() if dokument_zaplaty is not None and dokument_zaplaty.strip() else None
    wiersz = conn.execute(
        "SELECT rolnik_id, numer, data_nabycia, data_wystawienia, zwiazane_z_dostawa, "
        "faktura_zakupu_id, faktura_zakupu_wystawienia_id FROM faktura_rr WHERE id = ?",
        (faktura_rr_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma faktury VAT RR o id={faktura_rr_id}.", kod="rr.brak_faktury")
    if conn.execute("SELECT rodzaj FROM faktura_rr WHERE id = ?", (faktura_rr_id,)).fetchone()[0] == "korekta":
        raise NieprawidloweDaneError(
            "Faktura VAT RR KOREKTA nie jest zapłacona osobno: jej różnica rozlicza się przy fakturze pierwotnej.",
            kod="rr.korekta_nie_do_zaplaty",
        )
    (
        rolnik_id,
        numer,
        data_nabycia_txt,
        data_wystawienia_txt,
        zwiazane,
        zaksiegowana,
        zakup_wystawienia_id,
    ) = tuple(wiersz)
    if zaksiegowana is not None:
        raise NieprawidloweDaneError(f"Faktura {numer} jest już zapłacona i zaksięgowana.", kod="rr.juz_zaplacona")
    data_wystawienia = date.fromisoformat(data_wystawienia_txt)
    data_nabycia = date.fromisoformat(data_nabycia_txt)
    if data_zaplaty < data_nabycia:
        # Art. 116 ust. 6 nie wymaga zapłaty po wystawieniu. Zapłata przed nabyciem to zaliczka, a program jej nie prowadzi.
        raise NieprawidloweDaneError(
            f"Zapłata {data_zaplaty.isoformat()} jest przed datą nabycia {data_nabycia.isoformat()}. "
            "Zaliczki program nie prowadzi: wpisz zapłatę od dnia nabycia.",
            kod="rr.zaplata_przed_nabyciem",
        )
    rolnik = _rolnik(conn, rolnik_id)
    rachunek_rolnika = rolnik[4]
    tytul_wskazuje = tytul_przelewu is not None and dom.tytul_wskazuje_numer_i_date(
        tytul_przelewu, numer, data_wystawienia
    )
    decyzja = dom.decyzja_odliczenia(
        zwiazane_z_dostawa=bool(zwiazane),
        nabywca_vat_czynny=uslugi_zwolnienie_vat.status_vat_na_dzien(cfg, conn, data_zaplaty) == "czynny",
        forma=forma,
        rachunek_zaplaty=rachunek_zaplaty,
        rachunek_rolnika=rachunek_rolnika,
        tytul_wskazuje_fakture=tytul_wskazuje,
        dokument_zaplaty_podany=dokument_czysty is not None,
    )
    stan = rv_model.stan_biezacy_rr(conn, faktura_rr_id)
    netto, zwrot, brutto = stan.netto, stan.zwrot, stan.brutto
    miesiac = data_zaplaty.strftime("%Y-%m")
    miesiac_wystawienia = data_wystawienia.strftime("%Y-%m")
    if not decyzja.ma_prawo and zwrot <= 0:
        # Bez zwrotu nie ma czego zapisać w KPiR; zerowa faktura po korektach nie ma zapłaty do wykonania.
        raise NieprawidloweDaneError(
            f"Faktura {numer} po korektach ma zwrot zero: nie ma czego zapisać jako zwrotu w KPiR. Faktura skorygowana "
            "do zera nie wymaga zapłaty.",
            kod="rr.zaplata_zero",
        )
    if not decyzja.ma_prawo:
        # Zwrot bez odliczenia idzie w koszt miesiąca wystawienia, więc ten miesiąc musi być otwarty.
        _wymagaj_miesiaca_kpir(conn, data_wystawienia, "zwrotu", wyjscie=_WYJSCIE_ZWROT_ZAMKNIETY_MIESIAC)
    eksport: list[Path] = []
    with operacja(conn, kontekst), transakcja(conn):
        wymagaj_przed_zakonczeniem(cfg, conn, data_zaplaty)
        if zakup_wystawienia_id is None:
            # Faktura z czasu przed wpisem kosztu przy wystawieniu: netto idzie do KPiR teraz, w miesiącu wystawienia.
            _wymagaj_miesiaca_kpir(conn, data_wystawienia, "wystawienia", wyjscie=_WYJSCIE_ZAMKNIETY_MIESIAC)
            fz_id, _ = _zaksieguj_netto(
                conn,
                cfg,
                faktura_rr_id=faktura_rr_id,
                numer=numer,
                rolnik=rolnik,
                data_nabycia=data_nabycia,
                data_wystawienia=data_wystawienia,
                netto=netto,
                zwrot=zwrot,
            )
        else:
            fz_id = int(zakup_wystawienia_id)
        conn.execute("UPDATE faktura_zakupu SET data_zaplaty = ? WHERE id = ?", (data_zaplaty.isoformat(), fz_id))
        if decyzja.ma_prawo:
            prawo = "pelne"
            k42: str | None = str(netto)
            k43: str | None = str(zwrot)
        else:
            prawo = "brak"
            k42 = None
            k43 = None
        cursor_rejestr = conn.execute(
            """
            INSERT INTO rejestr_vat_zakup (
                okres, faktura_zakupu_id, nr_dostawcy, nazwa_dostawcy, dowod_zakupu,
                data_zakupu, data_wplywu, nr_ksef, off, bfk, dokument_zakupu, imp,
                prawo_do_odliczenia, srodek_trwaly, k_42, k_43
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0, 1, 'VAT_RR', 0, ?, 0, ?, ?)
            """,
            (
                miesiac,
                fz_id,
                _identyfikator_dostawcy(rolnik),
                rolnik[0],
                numer,
                data_wystawienia.isoformat(),
                data_wystawienia.isoformat(),
                prawo,
                k42,
                k43,
            ),
        )
        rejestr_zakup_id = int(cursor_rejestr.lastrowid or 0)
        zwrot_wpis_id: int | None = None
        zwrot_w_kpir: Decimal | None = None
        if not decyzja.ma_prawo:
            zwrot_wpis_id = kpir_model.zaksieguj_zwrot_rr_w_koszcie(
                conn,
                faktura_zakupu_id=fz_id,
                rok=data_wystawienia.year,
                miesiac=miesiac_wystawienia,
                data_zdarzenia=data_wystawienia,
                numer=numer,
                nazwa_rolnika=rolnik[0],
                nip_rolnika=rolnik[3],
                kwota=zwrot,
            )
            zwrot_w_kpir = zwrot
        conn.execute(
            """
            UPDATE faktura_rr
               SET faktura_zakupu_id = ?, data_zaplaty = ?, forma_zaplaty = ?, rachunek_zaplaty = ?,
                   dokument_zaplaty = ?, ma_prawo_odliczenia = ?, powod_odliczenia = ?
             WHERE id = ?
            """,
            (
                fz_id,
                data_zaplaty.isoformat(),
                forma,
                rachunek_zaplaty,
                dokument_czysty,
                1 if decyzja.ma_prawo else 0,
                decyzja.powod,
                faktura_rr_id,
            ),
        )
        if forma == "gotowka":
            # Gotówka nie przechodzi przez wyciąg, więc bez tego zapisu faktura wyglądałaby na nieopłaconą.
            uslugi_kontrahenci.zapisz_gotowke_rr(
                conn,
                faktura_zakupu_id=fz_id,
                data=data_zaplaty,
                kwota_tekst=str(brutto),
                kontekst=kontekst,
            )
        lata = sorted({data_zaplaty.year} | ({data_wystawienia.year} if zwrot_wpis_id is not None else set()))
        po_zatwierdzeniu(conn, lambda: eksport.extend(eksportuj_po_zmianie(cfg, conn, *lata)))
    return WynikZaplatyRR(
        faktura_rr_id=faktura_rr_id,
        faktura_zakupu_id=fz_id,
        numer=numer,
        ma_prawo_odliczenia=decyzja.ma_prawo,
        powod=decyzja.powod,
        okres_vat=miesiac,
        rejestr_zakup_id=rejestr_zakup_id,
        zwrot_kpir_wpis_id=zwrot_wpis_id,
        zwrot_w_kpir=zwrot_w_kpir,
        eksport=eksport,
    )


_WYJSCIE_DOPLATA_ZAMKNIETY_MIESIAC = (
    "dopłata bez odliczenia wchodzi w koszt KPiR w miesiącu korekty, który jest zamknięty, a program nie przenosi "
    "kosztu do innego miesiąca. Jeśli dopłata poszła na rachunek rolnika z numerem i datą korekty w tytule albo "
    "dokumencie, odliczenie idzie bez wpisu w KPiR (art. 116 ust. 6b i 6c ustawy o VAT): podaj te dane w `rr rozlicz-korekte`. "
    "Jeśli nie, zgłoś to biuru rachunkowemu, bo ujęcie dopłaty w zamkniętym miesiącu to decyzja księgowa."
)

#: Zdanie rejestru dla korekt po zapłacie, które się znoszą (bez wiersza VAT).
POWOD_KOREKT_ZNOSZACYCH_SIE = (
    "korekty po zapłacie znoszą się nawzajem: zwrot i dopłata nie zmieniają odliczenia ani KPiR, więc wiersz "
    "rejestru nie powstaje (art. 116 ust. 6a pkt 1 ustawy o VAT)"
)

_WYJSCIE_COFNIECIE_ZAMKNIETY_MIESIAC = (
    "storno zwrotu w koszcie idzie w miesiąc wystawienia, który jest zamknięty. Zgłoś to biuru rachunkowemu, "
    "bo korekta KPiR za zamknięty miesiąc to decyzja księgowa, nie program."
)


@dataclass(frozen=True)
class WynikCofnieciaZaplatyRR:
    faktura_rr_id: int
    faktura_zakupu_id: int
    numer: str
    #: Wpis storna zwrotu w KPiR (ze znakiem minus, w miesiącu wystawienia); `None`, gdy zwrot nie był w koszcie.
    storno_kpir_wpis_id: int | None
    eksport: list[Path]


def cofnij_zaplate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_rr_id: int,
) -> WynikCofnieciaZaplatyRR:
    """Cofa błędnie zapisaną zapłatę faktury RR: pola zapłaty i odliczenia w fakturze, wiersz rejestru VAT zakupu,
    zapis gotówki bez rachunku i zwrot wpisany w koszt KPiR. Koszt netto zostaje w KPiR z dnia wystawienia,
    a faktura wraca do stanu sprzed zapłaty: ponowna zapłata przechodzi i nie dubluje netto.

    Zwrot w koszcie wraca stornem (wpis ze znakiem minus w miesiącu wystawienia), a nie usunięciem wpisu,
    bo KPiR ma ciągłe numery `lp`. Cofnięcie błędu idzie w miesiąc pierwotnego kosztu (art. 22 ust. 7c PIT,
    oczywista omyłka), więc zamknięty miesiąc wystawienia odmawia przed zapisem. Rejestr VAT zakupu nie ma
    blokady: złożony JPK dostaje korektę w następnej generacji, jak przy cofnięciu zapłaty z podatków
    (`vat_kasowy.cofnij_zaplate`). Dziennik zdarzeń niesie stan sprzed cofnięcia."""
    wymagaj_ksiege_podatkowej(cfg)
    wiersz = conn.execute(
        "SELECT numer, data_wystawienia, data_zaplaty, forma_zaplaty, faktura_zakupu_id, ma_prawo_odliczenia, "
        "rolnik_id, rachunek_zaplaty, dokument_zaplaty "
        "FROM faktura_rr WHERE id = ?",
        (faktura_rr_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma faktury VAT RR o id={faktura_rr_id}.", kod="rr.brak_faktury")
    (
        numer,
        data_wystawienia_txt,
        data_zaplaty_txt,
        forma,
        fz_id,
        ma_prawo,
        rolnik_id,
        rachunek,
        dokument,
    ) = tuple(wiersz)
    if conn.execute("SELECT rodzaj FROM faktura_rr WHERE id = ?", (faktura_rr_id,)).fetchone()[0] == "korekta":
        raise NieprawidloweDaneError(
            "Faktura VAT RR KOREKTA nie ma zapłaty do cofnięcia: cofa się zapłatę faktury pierwotnej.",
            kod="rr.korekta_nie_do_cofniecia",
        )
    if fz_id is None or data_zaplaty_txt is None:
        raise NieprawidloweDaneError(
            f"Faktura {numer} nie jest zapłacona, więc nie ma zapłaty do cofnięcia.", kod="rr.nie_zaplacona"
        )
    if conn.execute(
        "SELECT 1 FROM faktura_rr WHERE korygowana_id = ? AND po_zaplacie = 1 LIMIT 1", (faktura_rr_id,)
    ).fetchone() is not None:
        raise NieprawidloweDaneError(
            f"Faktura {numer} ma korektę wystawioną po zapłacie: korekta zmieniła KPiR i rejestr VAT, a program "
            "nie odwraca korekty. Zgłoś to biuru rachunkowemu.",
            kod="rr.korekta_po_zaplacie",
        )
    data_wystawienia = date.fromisoformat(str(data_wystawienia_txt))
    data_zaplaty = date.fromisoformat(str(data_zaplaty_txt))
    stan = rv_model.stan_biezacy_rr(conn, faktura_rr_id)
    zwrot = stan.zwrot
    brutto = stan.brutto
    # `ma_prawo_odliczenia = 0` znaczy, że zwrot wszedł w koszt KPiR w miesiącu wystawienia.
    storno = ma_prawo == 0
    rolnik = _rolnik(conn, int(rolnik_id))
    if storno:
        _wymagaj_miesiaca_kpir(
            conn, data_wystawienia, "zwrotu", wyjscie=_WYJSCIE_COFNIECIE_ZAMKNIETY_MIESIAC
        )
    eksport: list[Path] = []
    with operacja(conn, kontekst), transakcja(conn):
        rejestr_przed = [
            {"okres": w[1], "prawo_do_odliczenia": w[2], "k_42": w[3], "k_43": w[4]}
            for w in conn.execute(
                "SELECT id, okres, prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
                (fz_id,),
            ).fetchall()
        ]
        storno_id: int | None = None
        if storno:
            storno_id = kpir_model.zaksieguj_korekte_kosztu_rr(
                conn,
                faktura_zakupu_id=int(fz_id),
                rok=data_wystawienia.year,
                miesiac=data_wystawienia.strftime("%Y-%m"),
                data_zdarzenia=data_wystawienia,
                numer=str(numer),
                nazwa_rolnika=rolnik[0],
                nip_rolnika=rolnik[3],
                kwota=-zwrot,
                prefiks="Storno zwrotu zryczałtowanego: ",
                ogon=f", faktura VAT RR {numer}, zapłata cofnięta po wpisie (art. 22 ust. 7c ustawy o PIT)",
            )
        gotowka_przed: list[int] = []
        if forma == "gotowka":
            # Zapis gotówki wpisuje się z kwotą brutto faktury (`zapisz_gotowke_rr`), więc szukamy po tej kwocie.
            for zapis_id, kwota in conn.execute(
                "SELECT id, kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ? AND data = ?",
                (fz_id, data_zaplaty_txt),
            ).fetchall():
                if Decimal(str(kwota)) == brutto:
                    gotowka_przed.append(int(zapis_id))
            if not gotowka_przed:
                raise NieprawidloweDaneError(
                    f"Nie ma zapisu gotówki {brutto} zł z dnia {data_zaplaty_txt} dla faktury {numer}, "
                    "więc nie ma czego cofnąć. Program nie zgaduje, który zapis usunąć.",
                    kod="rr.brak_zapisu_gotowki",
                )
            for zapis_id in gotowka_przed:
                conn.execute("DELETE FROM zaplata_bez_rachunku WHERE id = ?", (zapis_id,))
        conn.execute("UPDATE faktura_zakupu SET data_zaplaty = NULL WHERE id = ?", (fz_id,))
        conn.execute("DELETE FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (fz_id,))
        conn.execute(
            "UPDATE faktura_rr SET faktura_zakupu_id = NULL, data_zaplaty = NULL, forma_zaplaty = NULL, "
            "rachunek_zaplaty = NULL, dokument_zaplaty = NULL, ma_prawo_odliczenia = NULL, powod_odliczenia = NULL "
            "WHERE id = ?",
            (faktura_rr_id,),
        )
        dziennik.zapisz(
            conn,
            operacja="rr_zaplata_cofnieta",
            encja="faktura_rr",
            encja_id=faktura_rr_id,
            dane_przed={
                "numer": str(numer),
                "faktura_zakupu_id": int(fz_id),
                "data_zaplaty": str(data_zaplaty_txt),
                "forma_zaplaty": forma,
                "rachunek_zaplaty": rachunek,
                "dokument_zaplaty": dokument,
                "ma_prawo_odliczenia": ma_prawo,
                "rejestr_vat": rejestr_przed,
                "zaplata_bez_rachunku_id": gotowka_przed,
                "zwrot_w_koszcie": str(zwrot) if storno else None,
                "storno_kpir_wpis_id": storno_id,
            },
        )
        lata = sorted({data_zaplaty.year} | ({data_wystawienia.year} if storno_id is not None else set()))
        po_zatwierdzeniu(conn, lambda: eksport.extend(eksportuj_po_zmianie(cfg, conn, *lata)))
    return WynikCofnieciaZaplatyRR(
        faktura_rr_id=faktura_rr_id,
        faktura_zakupu_id=int(fz_id),
        numer=str(numer),
        storno_kpir_wpis_id=storno_id,
        eksport=eksport,
    )


_WYJSCIE_KOREKTA_ZAMKNIETY_MIESIAC = (
    "korekta kosztu idzie w miesiąc, który jest zamknięty. Zgłoś to biuru rachunkowemu, bo korekta KPiR za zamknięty "
    "miesiąc to decyzja księgowa, nie program. Wybór „oczywista omyłka” przenosi wpis w miesiąc pierwotnego kosztu."
)


@dataclass(frozen=True)
class WynikKorektyRR:
    id: int
    numer: str
    netto_przed: Decimal
    netto_po: Decimal
    zwrot_przed: Decimal
    zwrot_po: Decimal
    #: Wpis KPiR zmiany kosztu (ze znakiem), w miesiącu wybranym według art. 22 ust. 7c PIT.
    kpir_wpis_id: int
    kpir_miesiac: str
    #: Korekta faktury zapłaconej z odliczeniem czeka na `rozlicz_korekte`: zwrot albo dopłata różnicy.
    do_rozliczenia: bool
    eksport: list[Path]


def skoryguj_fakture(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_rr_id: int,
    data_wystawienia_korekty: date,
    ilosc: str,
    cena: str,
    oczywista_omylka: bool | None,
    przyczyna: str | None = None,
) -> WynikKorektyRR:
    """Wystawia Fakturę VAT RR KOREKTA (art. 116 ust. 5d–5f ustawy o VAT) do faktury pierwotnej `faktura_rr_id`.

    Korekta niesie nowe ilość i cenę, a netto i zwrot liczy jak przy wystawieniu. Różnica netto idzie do KPiR
    w miesiącu wybranym przez `oczywista_omylka` (art. 22 ust. 7c PIT): tak, zwykła zmiana w miesiącu otrzymania
    korekty; tak przy oczywistej omyłce, w miesiącu pierwotnego kosztu. Zwrot wchodzi do KPiR tylko wtedy, gdy
    zapłata była bez odliczenia. Przy zapłacie z odliczeniem korekta nie zapisuje rejestru VAT: różnicę zwrotu
    rozlicza `rozlicz_korekte`, gdy rolnik ją zwróci albo nabywca dopłaci (art. 116 ust. 6a pkt 1 i ust. 6b),
    bo dopiero wtedy wiadomo, w którym okresie wchodzi do odliczenia. Faktura pierwotna dostaje nowe wartości,
    a wiersz korekty trzyma je razem z wartościami sprzed korekty do wydruku."""
    wymagaj_ksiege_podatkowej(cfg)
    if oczywista_omylka is None:
        raise NieprawidloweDaneError(
            "Wybierz, czy korekta wynika z oczywistej omyłki (art. 22 ust. 7c ustawy o PIT). Od tego zależy miesiąc "
            "wpisu w KPiR, a program nie zgaduje.",
            kod="rr.korekta_omylka_brak_wyboru",
        )
    wiersz = conn.execute(
        "SELECT rodzaj, numer, data_nabycia, data_wystawienia, zwiazane_z_dostawa, produkt, klasa_jakosc, jednostka, "
        "stawka_zwrotu, rolnik_id, faktura_zakupu_wystawienia_id, faktura_zakupu_id, "
        "ma_prawo_odliczenia, forma_zaplaty FROM faktura_rr WHERE id = ?",
        (faktura_rr_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma faktury VAT RR o id={faktura_rr_id}.", kod="rr.brak_faktury")
    (
        rodzaj,
        numer,
        data_nabycia_txt,
        data_wystawienia_txt,
        zwiazane,
        produkt,
        klasa,
        jednostka,
        stawka_txt,
        rolnik_id,
        fz_wystawienia_id,
        fz_zaplaty_id,
        prawo,
        forma,
    ) = tuple(wiersz)
    if rodzaj == "korekta":
        raise NieprawidloweDaneError(
            "Korektę wystawia się do faktury pierwotnej, nie do korekty: podaj id faktury VAT RR.",
            kod="rr.korekta_do_korekty",
        )
    data_wystawienia = date.fromisoformat(str(data_wystawienia_txt))
    if data_wystawienia_korekty < data_wystawienia:
        raise NieprawidloweDaneError(
            f"Korekta z {data_wystawienia_korekty.isoformat()} nie może być wystawiona przed fakturą z "
            f"{data_wystawienia.isoformat()}.",
            kod="rr.korekta_data",
        )
    ilosc_dec = _dziesietna(ilosc, "ilość", zero_dozwolone=True)
    cena_dec = _cena_jednostkowa(cena)
    stan = rv_model.stan_biezacy_rr(conn, faktura_rr_id)
    netto_przed = stan.netto
    zwrot_przed = stan.zwrot
    stawka = Decimal(str(stawka_txt))
    netto_po = (ilosc_dec * cena_dec).quantize(dom.GROSZ, rounding=ROUND_HALF_UP)
    if netto_po == netto_przed:
        raise NieprawidloweDaneError(
            "Korekta nie zmienia wartości nabytych produktów: ilość i cena są takie jak na fakturze.",
            kod="rr.korekta_bez_zmiany",
        )
    zwrot_po = dom.zwrot(netto_po, stawka).kwota
    d_netto = netto_po - netto_przed
    d_zwrot = zwrot_po - zwrot_przed
    zaplacona = fz_zaplaty_id is not None
    z_odliczeniem = zaplacona and prawo == 1
    if zaplacona and not z_odliczeniem and forma == "gotowka":
        raise NieprawidloweDaneError(
            "Zapłata gotówką ma zapis o kwocie brutto, którego korekta nie zmienia. Cofnij zapłatę "
            "(`rr cofnij-zaplate`), wystaw korektę i zapłać ponownie.",
            kod="rr.korekta_gotowka",
        )
    rolnik = _rolnik(conn, int(rolnik_id))
    if rolnik[5] == 1:
        raise NieprawidloweDaneError(
            "Rolnik wskazał nabywcę w KSeF, więc faktura VAT RR idzie wyłącznie przez KSeF (art. 116 ust. 3i "
            "ustawy o VAT). Program nie wystawia jej poza KSeF.",
            kod="rr.rolnik_wskazany_w_ksef",
        )
    if fz_wystawienia_id is None:
        # Faktura sprzed migracji 0244 nie ma wiersza kosztu z wystawienia. Netto stanu wyjściowego wchodzi do KPiR
        # w miesiącu wystawienia, zanim wpadnie różnica korekty, więc ten miesiąc musi być otwarty.
        _wymagaj_miesiaca_kpir(conn, data_wystawienia, "wystawienia", wyjscie=_WYJSCIE_ZAMKNIETY_MIESIAC)
    if oczywista_omylka:
        data_kpir = data_wystawienia
        ogon_podstawy = ", oczywista omyłka, miesiąc pierwotnego kosztu (art. 22 ust. 7c ustawy o PIT)"
    else:
        data_kpir = data_wystawienia_korekty
        ogon_podstawy = ", miesiąc otrzymania korekty (art. 22 ust. 7c ustawy o PIT)"
    miesiac_kpir = data_kpir.strftime("%Y-%m")
    _wymagaj_miesiaca_kpir(conn, data_kpir, "korekty", wyjscie=_WYJSCIE_KOREKTA_ZAMKNIETY_MIESIAC)
    kwota_kpir = d_netto + (d_zwrot if zaplacona and not z_odliczeniem else Decimal("0"))
    rok_wystawienia = data_wystawienia_korekty.year
    przyczyna_czysta = przyczyna.strip() if przyczyna is not None and przyczyna.strip() else None
    eksport: list[Path] = []
    with operacja(conn, kontekst), transakcja(conn):
        wymagaj_przed_zakonczeniem(cfg, conn, data_kpir)
        if fz_wystawienia_id is None:
            fz_wystawienia_id, _ = _zaksieguj_netto(
                conn,
                cfg,
                faktura_rr_id=faktura_rr_id,
                numer=str(numer),
                rolnik=rolnik,
                data_nabycia=date.fromisoformat(str(data_nabycia_txt)),
                data_wystawienia=data_wystawienia,
                netto=netto_przed,
                zwrot=zwrot_przed,
            )
        # Art. 116 ust. 5e pkt 3: korekta niesie dane z faktury pierwotnej, a nie z bieżącego rekordu rolnika.
        dostawca = conn.execute(
            "SELECT dostawca_nazwa, dostawca_adres FROM faktura_rr WHERE id = ?", (faktura_rr_id,)
        ).fetchone()
        if dostawca is None or dostawca[0] is None or dostawca[1] is None:
            raise NieprawidloweDaneError(
                f"Faktura {numer} nie ma zapisanych danych dostawcy, a korekta musi je nieść z faktury pierwotnej.",
                kod="rr.brak_danych_dostawcy",
            )
        kolejny = int(
            conn.execute(
                "SELECT COALESCE(MAX(numer_kolejny), 0) + 1 FROM faktura_rr WHERE rok = ?", (rok_wystawienia,)
            ).fetchone()[0]
        )
        numer_korekty = dom.numer(rok_wystawienia, kolejny)
        kpir_wpis_id = kpir_model.zaksieguj_korekte_kosztu_rr(
            conn,
            faktura_zakupu_id=int(fz_wystawienia_id),
            rok=data_kpir.year,
            miesiac=miesiac_kpir,
            data_zdarzenia=data_kpir,
            numer=numer_korekty,
            nazwa_rolnika=rolnik[0],
            nip_rolnika=rolnik[3],
            kwota=kwota_kpir,
            prefiks="Korekta faktury VAT RR: ",
            ogon=f" do faktury VAT RR {numer} (korekta {numer_korekty}){ogon_podstawy}",
        )
        cursor = conn.execute(
            """
            INSERT INTO faktura_rr (
                rolnik_id, rok, numer_kolejny, numer, data_nabycia, data_wystawienia,
                zwiazane_z_dostawa, produkt, klasa_jakosc, jednostka, ilosc, cena_jednostkowa, wartosc_netto,
                stawka_zwrotu, kwota_zwrotu, wartosc_brutto, rodzaj, korygowana_id, przyczyna_korekty,
                oczywista_omylka, po_zaplacie, wartosc_netto_przed, kwota_zwrotu_przed,
                dostawca_nazwa, dostawca_adres
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'korekta', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rolnik_id,
                rok_wystawienia,
                kolejny,
                numer_korekty,
                data_nabycia_txt,
                data_wystawienia_korekty.isoformat(),
                zwiazane,
                produkt,
                klasa,
                jednostka,
                str(ilosc_dec),
                str(cena_dec),
                str(netto_po),
                str(stawka),
                str(zwrot_po),
                str(netto_po + zwrot_po),
                faktura_rr_id,
                przyczyna_czysta,
                1 if oczywista_omylka else 0,
                1 if zaplacona else 0,
                str(netto_przed),
                str(zwrot_przed),
                dostawca[0],
                dostawca[1],
            ),
        )
        korekta_id = int(cursor.lastrowid or 0)
        dziennik.zapisz(
            conn,
            operacja="korekta_rr",
            encja="faktura_rr",
            encja_id=korekta_id,
            dane_po={
                "faktura_rr_id": faktura_rr_id,
                "numer": numer_korekty,
                "netto_przed": str(netto_przed),
                "netto_po": str(netto_po),
                "zwrot_przed": str(zwrot_przed),
                "zwrot_po": str(zwrot_po),
                "kpir_wpis_id": kpir_wpis_id,
                "kpir_miesiac": miesiac_kpir,
                "oczywista_omylka": bool(oczywista_omylka),
            },
        )
        lata = sorted({rok_wystawienia, data_kpir.year})
        po_zatwierdzeniu(conn, lambda: eksport.extend(eksportuj_po_zmianie(cfg, conn, *lata)))
    return WynikKorektyRR(
        id=korekta_id,
        numer=numer_korekty,
        netto_przed=netto_przed,
        netto_po=netto_po,
        zwrot_przed=zwrot_przed,
        zwrot_po=zwrot_po,
        kpir_wpis_id=kpir_wpis_id,
        kpir_miesiac=miesiac_kpir,
        do_rozliczenia=z_odliczeniem and d_zwrot != 0,
        eksport=eksport,
    )


@dataclass(frozen=True)
class WynikRozliczeniaKorektyRR:
    korekta_id: int
    numer: str
    #: `zwrot` (rolnik zwrócił część zwrotu) albo `doplata` (nabywca dopłacił różnicę).
    rodzaj: str
    #: Zmiana kwoty zryczałtowanego zwrotu ze znakiem: ujemna przy zwrocie, dodatnia przy dopłacie.
    zmiana_zwrotu: Decimal
    ma_prawo_odliczenia: bool
    powod: str
    okres_vat: str
    #: `None`, gdy korekty się znoszą i rejestr nie dostaje wiersza.
    rejestr_zakup_id: int | None
    #: Dopłata bez odliczenia idzie w koszt KPiR (art. 23 ust. 1 pkt 43 lit. a PIT); przy prawie `None`.
    kpir_wpis_id: int | None
    eksport: list[Path]
    #: Zdanie o korekcie ewidencji, gdy wiersz rejestru wchodzi w okres ze złożonym JPK; inaczej `None`.
    korekta_jpk: str | None = None


def rozlicz_korekte(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    korekta_id: int,
    data_przeplywu: date,
    rachunek: str | None,
    tytul_przelewu: str | None,
    dokument_zaplaty: str | None,
    dokument_ma_numer_korekty: bool,
    dzisiaj: date | None = None,
) -> WynikRozliczeniaKorektyRR:
    """Rozlicza zwrot albo dopłatę różnicy zryczałtowanego zwrotu z korekty faktury zapłaconej z odliczeniem.
    Wiersz rejestru VAT korekty powstaje w okresie `data_przeplywu` (art. 116 ust. 6a pkt 1 i ust. 6b).

    Zwrot zawsze zmniejsza odliczenie. Dopłata daje odliczenie tylko na rachunek rolnika z numerem i datą korekty
    w tytule albo dokumencie (ust. 6b i 6c). Bez tego wpis ma prawo `brak`, a koszt dopłaty idzie do KPiR.

    Data przepływu nie wcześniejsza niż wystawienie korekty i nie z przyszłości (`dzisiaj`, domyślnie dziś)."""
    wymagaj_ksiege_podatkowej(cfg)
    wiersz = conn.execute(
        "SELECT k.rodzaj, k.numer, k.data_wystawienia, k.data_nabycia, k.po_zaplacie, k.rozliczenie_zakup_id, k.wartosc_netto, "
        "k.wartosc_netto_przed, k.kwota_zwrotu, k.kwota_zwrotu_przed, k.oczywista_omylka, k.rolnik_id, "
        "p.numer, p.data_wystawienia, p.ma_prawo_odliczenia, p.faktura_zakupu_wystawienia_id "
        "FROM faktura_rr k JOIN faktura_rr p ON p.id = k.korygowana_id WHERE k.id = ?",
        (korekta_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma korekty VAT RR o id={korekta_id}.", kod="rr.brak_faktury")
    (
        rodzaj,
        numer_korekty,
        data_korekty_txt,
        data_nabycia_txt,
        po_zaplacie,
        rozliczona,
        netto_po,
        netto_przed,
        zwrot_po,
        zwrot_przed,
        oczywista_omylka,
        rolnik_id,
        numer,
        data_wystawienia_txt,
        prawo_pierwotnej,
        fz_wystawienia_id,
    ) = tuple(wiersz)
    if rodzaj != "korekta":
        raise NieprawidloweDaneError(
            "Rozlicza się korektę faktury VAT RR, a nie fakturę pierwotną. Podaj id korekty.",
            kod="rr.rozliczenie_nie_korekta",
        )
    if po_zaplacie != 1:
        raise NieprawidloweDaneError(
            f"Korekta {numer_korekty} nie ma zwrotu do rozliczenia: faktura {numer} nie była zapłacona, więc jej "
            "różnica wchodzi w zapłatę.",
            kod="rr.rozliczenie_bez_zaplaty",
        )
    przeplyw = conn.execute("SELECT data_przeplywu FROM faktura_rr WHERE id = ?", (korekta_id,)).fetchone()[0]
    if przeplyw is not None or rozliczona is not None:
        raise NieprawidloweDaneError(f"Korekta {numer_korekty} jest już rozliczona.", kod="rr.juz_rozliczona")
    pierwotna_id = int(conn.execute("SELECT korygowana_id FROM faktura_rr WHERE id = ?", (korekta_id,)).fetchone()[0])
    # Rozliczenie zamyka razem wszystkie nierozliczone korekty po zapłacie, od pierwszej z nich do tej. Zmiana liczona
    # jest od stanu sprzed pierwszej, więc korekty znoszące się nawzajem dają zero i nie idą do rejestru.
    grupa = conn.execute(
        "SELECT id, wartosc_netto_przed, kwota_zwrotu_przed FROM faktura_rr WHERE korygowana_id = ? AND rodzaj = 'korekta' "
        "AND po_zaplacie = 1 AND data_przeplywu IS NULL AND id <= ? ORDER BY id",
        (pierwotna_id, korekta_id),
    ).fetchall()
    grupa_ids = [int(w[0]) for w in grupa]
    netto_rozl = Decimal(str(grupa[0][1]))
    zwrot_rozl = Decimal(str(grupa[0][2]))
    zmiana = Decimal(str(zwrot_po)) - zwrot_rozl
    d_netto = Decimal(str(netto_po)) - netto_rozl
    zerowa = zmiana == 0 and d_netto == 0
    if zerowa and len(grupa_ids) == 1:
        raise NieprawidloweDaneError(
            f"Korekta {numer_korekty} nie zmienia kwoty zryczałtowanego zwrotu, więc nie ma czego rozliczać.",
            kod="rr.rozliczenie_zero",
        )
    data_korekty = date.fromisoformat(str(data_korekty_txt))
    data_wystawienia = date.fromisoformat(str(data_wystawienia_txt))
    if data_przeplywu < data_korekty:
        raise NieprawidloweDaneError(
            f"Dzień przepływu {data_przeplywu.isoformat()} jest przed korektą z {data_korekty.isoformat()}. Przepływ "
            "rozlicza korektę, więc musi być od dnia jej wystawienia (art. 116 ust. 6c ustawy o VAT).",
            kod="rr.przeplyw_przed_korekta",
        )
    dzien_dzisiejszy = dzisiaj if dzisiaj is not None else date.today()
    if data_przeplywu > dzien_dzisiejszy:
        raise NieprawidloweDaneError(
            f"Dzień przepływu {data_przeplywu.isoformat()} jest w przyszłości. Rozlicza się przepływ, który już "
            "nastąpił.",
            kod="rr.przeplyw_w_przyszlosci",
        )
    rachunek_wpis = dom.znormalizuj_rachunek(rachunek) if rachunek is not None and rachunek.strip() else None
    dokument = dokument_zaplaty.strip() if dokument_zaplaty is not None and dokument_zaplaty.strip() else None
    tytul_wskazuje = tytul_przelewu is not None and dom.tytul_wskazuje_numer_i_date(
        tytul_przelewu, str(numer_korekty), data_korekty
    )
    if zerowa:
        # Korekty się znoszą: zwrot i dopłata nie zmieniają ani rejestru, ani KPiR, więc wiersza nie ma.
        eksport_roku: list[Path] = []
        with operacja(conn, kontekst), transakcja(conn):
            wymagaj_przed_zakonczeniem(cfg, conn, data_przeplywu)
            for id_korekty in grupa_ids:
                conn.execute(
                    "UPDATE faktura_rr SET data_przeplywu = ?, rozliczenie_powod = ? WHERE id = ?",
                    (data_przeplywu.isoformat(), POWOD_KOREKT_ZNOSZACYCH_SIE, id_korekty),
                )
            dziennik.zapisz(
                conn,
                operacja="rr_rozliczenie_korekty",
                encja="faktura_rr",
                encja_id=korekta_id,
                dane_po={"numer": str(numer_korekty), "rodzaj": "znosza_sie", "grupa": grupa_ids,
                         "data_przeplywu": data_przeplywu.isoformat()},
            )
            po_zatwierdzeniu(conn, lambda: eksport_roku.extend(eksportuj_po_zmianie(cfg, conn, data_przeplywu.year)))
        return WynikRozliczeniaKorektyRR(
            korekta_id=korekta_id,
            numer=str(numer_korekty),
            rodzaj="zwrot",
            zmiana_zwrotu=Decimal("0"),
            ma_prawo_odliczenia=True,
            powod=POWOD_KOREKT_ZNOSZACYCH_SIE,
            okres_vat=data_przeplywu.strftime("%Y-%m"),
            rejestr_zakup_id=None,
            kpir_wpis_id=None,
            eksport=eksport_roku,
        )
    rolnik = _rolnik(conn, int(rolnik_id))
    zwrot_wzrasta = zmiana > 0
    decyzja = dom.decyzja_rozliczenia_korekty(
        zwrot_wzrasta=zwrot_wzrasta,
        nabywca_vat_czynny=not zwrot_wzrasta
        or uslugi_zwolnienie_vat.status_vat_na_dzien(cfg, conn, data_przeplywu) == "czynny",
        rachunek_zaplaty=rachunek_wpis,
        rachunek_rolnika=rolnik[4],
        tytul_wskazuje_korekte=tytul_wskazuje,
        dokument_podany=dokument is not None and dokument_ma_numer_korekty,
    )
    okres_vat = data_przeplywu.strftime("%Y-%m")
    if prawo_pierwotnej != 1 and not zwrot_wzrasta:
        raise NieprawidloweDaneError(
            f"Korekta {numer_korekty} nie ma zwrotu do rozliczenia: faktura {numer} nie była zapłacona z odliczeniem, "
            "więc zwrot już jest w KPiR.",
            kod="rr.rozliczenie_bez_odliczenia",
        )
    if prawo_pierwotnej != 1 and not decyzja.ma_prawo:
        raise NieprawidloweDaneError(
            f"Dopłata z korekty {numer_korekty} nie daje odliczenia, a faktura {numer} nie była zapłacona z odliczeniem, "
            "więc dopłata już jest w KPiR. Rozliczenie nie zmienia wpisu.",
            kod="rr.rozliczenie_bez_odliczenia",
        )
    if prawo_pierwotnej != 1 and len(grupa_ids) > 1:
        raise NieprawidloweDaneError(
            "Korekty po zapłacie bez odliczenia rozlicza się po jednej: każda dopłata ma własny wpis KPiR.",
            kod="rr.rozliczenie_grupa_bez_odliczenia",
        )
    odliczone_n, odliczone_z = _odliczone_rr(conn, pierwotna_id)
    niezaodliczone_n = netto_rozl - odliczone_n
    niezaodliczone_z = zwrot_rozl - odliczone_z
    kpir_zwrot = Decimal("0")
    if zwrot_wzrasta:
        k42_wiersza = d_netto
        k43_wiersza = zmiana
    else:
        # Zwrot zmniejsza odliczenie najwyżej o kwotę, która weszła do odliczenia: najpierw schodzi część zwrotu,
        # której nie odliczono (np. dopłata gotówką), a reszta pomniejsza koszt KPiR.
        r_z = -zmiana
        odliczenie_z = max(Decimal("0"), r_z - max(Decimal("0"), niezaodliczone_z))
        kpir_zwrot = r_z - odliczenie_z
        r_n = -d_netto
        odliczenie_n = max(Decimal("0"), r_n - max(Decimal("0"), niezaodliczone_n))
        k42_wiersza = -odliczenie_n
        k43_wiersza = -odliczenie_z
    # Dopłata bez odliczenia idzie w koszt jak zwrot: miesiąc korekty, a przy oczywistej omyłce miesiąc pierwotnego
    # kosztu (art. 22 ust. 7c PIT), bo to ten sam wpis co różnica korekty.
    data_kpir = data_wystawienia if oczywista_omylka else data_korekty
    if kpir_zwrot > 0:
        _wymagaj_miesiaca_kpir(conn, data_kpir, "zwrotu", wyjscie=_WYJSCIE_KOREKTA_ZAMKNIETY_MIESIAC)
    if zwrot_wzrasta and (not decyzja.ma_prawo or prawo_pierwotnej == 0):
        _wymagaj_miesiaca_kpir(conn, data_kpir, "dopłaty", wyjscie=_WYJSCIE_DOPLATA_ZAMKNIETY_MIESIAC)
    eksport: list[Path] = []
    korekta_jpk: str | None = None
    with operacja(conn, kontekst), transakcja(conn):
        wymagaj_przed_zakonczeniem(cfg, conn, data_przeplywu)
        kpir_wpis_id: int | None = None
        if kpir_zwrot > 0:
            kpir_wpis_id = kpir_model.zaksieguj_korekte_kosztu_rr(
                conn,
                faktura_zakupu_id=int(fz_wystawienia_id),
                rok=data_kpir.year,
                miesiac=data_kpir.strftime("%Y-%m"),
                data_zdarzenia=data_kpir,
                numer=str(numer_korekty),
                nazwa_rolnika=rolnik[0],
                nip_rolnika=rolnik[3],
                kwota=-kpir_zwrot,
                prefiks="Zwrot zryczałtowany z korekty VAT RR: ",
                ogon=f", korekta VAT RR {numer_korekty} do faktury {numer}, zwrot części bez odliczenia (art. 23 ust. 1 pkt 43 lit. a PIT)",
            )
        if zwrot_wzrasta and prawo_pierwotnej == 0:
            # Dopłata po zapłacie bez odliczenia już weszła do KPiR przy korekcie: odliczenie ją z niego zdejmuje.
            kpir_wpis_id = kpir_model.zaksieguj_korekte_kosztu_rr(
                conn,
                faktura_zakupu_id=int(fz_wystawienia_id),
                rok=data_kpir.year,
                miesiac=data_kpir.strftime("%Y-%m"),
                data_zdarzenia=data_kpir,
                numer=str(numer_korekty),
                nazwa_rolnika=rolnik[0],
                nip_rolnika=rolnik[3],
                kwota=-zmiana,
                prefiks="Odliczenie dopłaty zryczałtowanego zwrotu: ",
                ogon=f", korekta VAT RR {numer_korekty} do faktury {numer}, dopłata na rachunek rolnika z odliczeniem (art. 116 ust. 6b ustawy o VAT)",
            )
        if zwrot_wzrasta and not decyzja.ma_prawo:
            kpir_wpis_id = kpir_model.zaksieguj_korekte_kosztu_rr(
                conn,
                faktura_zakupu_id=int(fz_wystawienia_id),
                rok=data_kpir.year,
                miesiac=data_kpir.strftime("%Y-%m"),
                data_zdarzenia=data_kpir,
                numer=str(numer_korekty),
                nazwa_rolnika=rolnik[0],
                nip_rolnika=rolnik[3],
                kwota=zmiana,
                prefiks="Dopłata zwrotu zryczałtowanego: ",
                ogon=f", korekta VAT RR {numer_korekty} do faktury {numer}, dopłata bez odliczenia (art. 23 ust. 1 pkt 43 lit. a PIT)",
            )
        # Wiersz zakupu korekty: rejestr VAT trzyma jeden wiersz na fakturę zakupu, więc korekta dostaje własny.
        cursor_fz = conn.execute(
            """
            INSERT INTO faktura_zakupu (
                nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
                data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
                data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
                zrodlo, kraj_dostawcy, dostawca_nr_vat, kurs_nbp, tabela_nbp,
                data_zaplaty, netto_pln, vat_obcy_pln, vat_obcy_do_kosztow,
                podatek_import_pln, data_wykonania, data_obowiazku, kurs_vat,
                tabela_vat, netto_vat_pln, usluga_zwolniona,
                prawo_do_odliczenia_importu, proporcja_odliczenia_importu
            ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PLN', '',
                      'poza_ksef', 'PL', ?, NULL, NULL,
                      NULL, ?, ?, 0,
                      NULL, ?, ?, NULL,
                      NULL, NULL, NULL,
                      NULL, NULL)
            """,
            (
                f"VATRRK/{numer_korekty}",
                numer_korekty,
                rolnik[0],
                cfg.firma_nip,
                data_korekty.isoformat(),
                data_korekty.isoformat(),
                data_korekty.isoformat(),
                data_korekty.isoformat(),
                str(d_netto),
                str(zmiana),
                str(d_netto + zmiana),
                f"PL{rolnik[3]}" if rolnik[3] else None,
                str(d_netto),
                str(zmiana),
                data_nabycia_txt,
                data_nabycia_txt,
            ),
        )
        fz_korekty_id = int(cursor_fz.lastrowid or 0)
        conn.execute(
            "UPDATE faktura_zakupu SET data_zaplaty = ?, status_ksiegowania = 'zaksiegowana' WHERE id = ?",
            (data_przeplywu.isoformat(), fz_korekty_id),
        )
        prawo = "pelne" if decyzja.ma_prawo and (k42_wiersza != 0 or k43_wiersza != 0) else "brak"
        rejestr_id = int(
            conn.execute(
                """
                INSERT INTO rejestr_vat_zakup (
                    okres, faktura_zakupu_id, nr_dostawcy, nazwa_dostawcy, dowod_zakupu,
                    data_zakupu, data_wplywu, nr_ksef, off, bfk, dokument_zakupu, imp,
                    prawo_do_odliczenia, srodek_trwaly, k_42, k_43
                ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0, 1, 'VAT_RR', 0, ?, 0, ?, ?)
                """,
                (
                    okres_vat,
                    fz_korekty_id,
                    _identyfikator_dostawcy(rolnik),
                    rolnik[0],
                    numer_korekty,
                    data_korekty.isoformat(),
                    data_korekty.isoformat(),
                    prawo,
                    str(k42_wiersza) if prawo == "pelne" else None,
                    str(k43_wiersza) if prawo == "pelne" else None,
                ),
            ).lastrowid
            or 0
        )
        for id_korekty in grupa_ids:
            conn.execute(
                "UPDATE faktura_rr SET data_przeplywu = ?, rozliczenie_prawo = ?, rozliczenie_rachunek = ?, "
                "rozliczenie_dokument = ?, rozliczenie_powod = ? WHERE id = ?",
                (data_przeplywu.isoformat(), 1 if decyzja.ma_prawo else 0, rachunek_wpis, dokument, decyzja.powod, id_korekty),
            )
        conn.execute("UPDATE faktura_rr SET rozliczenie_zakup_id = ? WHERE id = ?", (fz_korekty_id, korekta_id))
        if prawo != "brak":
            # Zdanie mówi o złożeniu tylko przy JPK, który obejmuje ten okres. Wysyłka bez wyniku dostaje osobne zdanie.
            if rv_model.jpk_zlozony_za_okres(conn, okres_vat):
                korekta_jpk = KOREKTA_JPK
            elif rv_model.wysylka_w_drodze_od(conn, okres_vat):
                korekta_jpk = KOREKTA_JPK_WYSYLKA
        dziennik.zapisz(
            conn,
            operacja="rr_rozliczenie_korekty",
            encja="faktura_rr",
            encja_id=korekta_id,
            dane_po={
                "numer": str(numer_korekty),
                "rodzaj": "zwrot" if not zwrot_wzrasta else "doplata",
                "zmiana_zwrotu": str(zmiana),
                "data_przeplywu": data_przeplywu.isoformat(),
                "ma_prawo_odliczenia": decyzja.ma_prawo,
                "okres_vat": okres_vat,
                "kpir_wpis_id": kpir_wpis_id,
            },
        )
        lata = sorted({data_przeplywu.year} | ({data_kpir.year} if kpir_wpis_id is not None else set()))
        po_zatwierdzeniu(conn, lambda: eksport.extend(eksportuj_po_zmianie(cfg, conn, *lata)))
    return WynikRozliczeniaKorektyRR(
        korekta_id=korekta_id,
        numer=str(numer_korekty),
        rodzaj="zwrot" if not zwrot_wzrasta else "doplata",
        zmiana_zwrotu=zmiana,
        ma_prawo_odliczenia=decyzja.ma_prawo,
        powod=decyzja.powod,
        okres_vat=okres_vat,
        rejestr_zakup_id=rejestr_id,
        kpir_wpis_id=kpir_wpis_id,
        eksport=eksport,
        korekta_jpk=korekta_jpk,
    )


def _odliczone_rr(conn: sqlite3.Connection, faktura_rr_id: int) -> tuple[Decimal, Decimal]:
    """Netto i VAT faktury RR, które naprawdę weszły do odliczenia: suma K_42 i K_43 wierszy rejestru faktury
    pierwotnej oraz wierszy VATRRK jej korekt. Zwrot zmniejsza odliczenie najwyżej do tej sumy (art. 116 ust. 6a pkt 1)."""
    faktury_zakupu = [
        int(w[0])
        for w in conn.execute(
            "SELECT faktura_zakupu_id FROM faktura_rr WHERE id = ? AND faktura_zakupu_id IS NOT NULL "
            "UNION SELECT rozliczenie_zakup_id FROM faktura_rr WHERE korygowana_id = ? AND rozliczenie_zakup_id IS NOT NULL",
            (faktura_rr_id, faktura_rr_id),
        ).fetchall()
    ]
    netto = Decimal("0")
    vat = Decimal("0")
    for fz_id in faktury_zakupu:
        for k42, k43 in conn.execute(
            "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (fz_id,)
        ).fetchall():
            if k42 is not None:
                netto += Decimal(str(k42))
            if k43 is not None:
                vat += Decimal(str(k43))
    return netto, vat


def _identyfikator_dostawcy(rolnik: tuple[object, ...]) -> str:
    """`NrDostawcy` dla faktury VAT RR: „W przypadku faktur VAT-RR wykazuje się NIP lub PESEL dostawcy”, a „BRAK”
    tylko gdy żadnego nie ma (broszura JPK_VAT z deklaracją, od 1.02.2026, opis pola NrDostawcy). Rolnik zawsze ma
    NIP albo PESEL (`rr.rolnik_bez_identyfikatora`), więc „BRAK” tu nie wystąpi."""
    return str(rolnik[3] or rolnik[2])


def lista(conn: sqlite3.Connection, rok: int | None = None) -> list[WierszRR]:
    """Faktury i korekty RR, najnowsze pierwsze. Bez `rok` wszystkie lata. Faktura pierwotna pokazuje wartości
    po korektach (`rv_model.stan_biezacy_rr`), a korekta swoje wartości i numer faktury korygowanej."""
    sql = (
        "SELECT f.id, f.numer, r.nazwa, f.data_nabycia, f.data_wystawienia, f.wartosc_netto, "
        "f.kwota_zwrotu, f.wartosc_brutto, f.data_zaplaty, f.forma_zaplaty, f.ma_prawo_odliczenia, "
        "f.powod_odliczenia, f.rodzaj, k.numer, f.po_zaplacie, f.rozliczenie_zakup_id, f.data_przeplywu, "
        "f.kwota_zwrotu_przed, k.ma_prawo_odliczenia FROM faktura_rr f JOIN rolnik_ryczaltowy r ON r.id = f.rolnik_id "
        "LEFT JOIN faktura_rr k ON k.id = f.korygowana_id"
    )
    parametry: tuple[object, ...] = ()
    if rok is not None:
        sql += " WHERE f.rok = ?"
        parametry = (rok,)
    sql += " ORDER BY f.data_wystawienia DESC, f.id DESC"
    wiersze = []
    for w in conn.execute(sql, parametry).fetchall():
        prawo = w[10]
        numer = str(w[1])
        rodzaj = str(w[12])
        wystawiona = date.fromisoformat(str(w[4]))
        if rodzaj == "faktura":
            stan = rv_model.stan_biezacy_rr(conn, int(w[0]))
            netto, zwrot, brutto = str(stan.netto), str(stan.zwrot), str(stan.brutto)
        else:
            netto, zwrot, brutto = str(w[5]), str(w[6]), str(w[7])
        do_rozl = (
            rodzaj == "korekta"
            and w[14] == 1
            and w[15] is None
            and w[18] == 1
            and Decimal(str(w[6])) != Decimal(str(w[17]))
        )
        wiersze.append(
            WierszRR(
                id=int(w[0]),
                numer=numer,
                rolnik_nazwa=str(w[2]),
                data_nabycia=str(w[3]),
                data_wystawienia=str(w[4]),
                wartosc_netto=netto,
                kwota_zwrotu=zwrot,
                wartosc_brutto=brutto,
                data_zaplaty=None if w[8] is None else str(w[8]),
                forma_zaplaty=None if w[9] is None else str(w[9]),
                ma_prawo_odliczenia=None if prawo is None else bool(prawo),
                powod_odliczenia=None if w[11] is None else str(w[11]),
                tytul_przelewu_podpowiedz=(
                    dom.tytul_korekty_podpowiedz(numer, wystawiona)
                    if do_rozl
                    else None
                    if rodzaj == "korekta" or w[8] is not None
                    else dom.tytul_podpowiedz(numer, wystawiona)
                ),
                rodzaj=rodzaj,
                numer_korygowanej=None if w[13] is None else str(w[13]),
                do_rozliczenia=do_rozl,
                data_przeplywu=None if w[16] is None else str(w[16]),
            )
        )
    return wiersze


def lista_rolnikow(conn: sqlite3.Connection) -> list[WierszRolnika]:
    """Rolnicy ryczałtowi wg nazwy: lista do wyboru w oknie i na stronie przy fakturze VAT RR."""
    return [
        WierszRolnika(
            id=int(w[0]),
            nazwa=str(w[1]),
            nip=w[2] or None,
            pesel_podany=bool(w[3]),
            rachunek=w[4] or None,
        )
        for w in conn.execute(
            "SELECT id, nazwa, nip, pesel, rachunek FROM rolnik_ryczaltowy ORDER BY nazwa, id"
        ).fetchall()
    ]


def _zaplata_korekty(wiersz: tuple[object, ...], pierwotna_z_odliczeniem: bool) -> str:
    """Wiersz wydruku o korekcie. Po zapłacie z odliczeniem może być jeszcze nierozliczona albo rozliczona (art. 116
    ust. 6a–6c): zwrot i dopłata idą wtedy osobnym przepływem, z numerem i datą korekty w dokumencie."""
    if wiersz[25] != 1:
        return "Korekta nie ma osobnej zapłaty: jej różnica rozlicza się przy zapłacie faktury pierwotnej."
    zmiana = Decimal(str(wiersz[10])) - Decimal(str(wiersz[22]))
    if not pierwotna_z_odliczeniem:
        return (
            f"Faktura pierwotna zapłacona bez odliczenia: różnica zwrotu {zmiana} zł weszła w koszt KPiR przy korekcie."
        )
    if wiersz[26] is None:
        return (
            "Faktura pierwotna zapłacona z odliczeniem: różnica zwrotu z tej korekty rozlicza się osobno. Zwrot przez "
            "rolnika zmniejsza odliczenie, a dopłata na jego rachunek je zwiększa (art. 116 ust. 6a pkt 1 i ust. 6b ustawy "
            "o VAT). Tytuł przelewu albo dokument niesie numer i datę tej korekty (ust. 6c)."
        )
    rodzaj = "zwrot" if zmiana < 0 else "dopłata"
    prawo = (
        "z odliczeniem (art. 116 ust. 6a pkt 1 albo 6b ustawy o VAT)"
        if wiersz[27] == 1
        else "bez odliczenia, koszt w KPiR (art. 23 ust. 1 pkt 43 lit. a PIT)"
    )
    tekst = f"Rozliczenie różnicy zwrotu: {rodzaj} {zmiana} zł dnia {wiersz[26]}, {prawo}."
    if wiersz[28]:
        tekst += f" Dokument: {wiersz[28]}."
    if wiersz[29]:
        tekst += f" Rachunek: {wiersz[29]}."
    return tekst


def pdf(cfg: Konfiguracja, conn: sqlite3.Connection, *, faktura_rr_id: int) -> Path:
    """Wydruk faktury RR do `20_BIEZACE/<rok>/vat-rr/`. Wydruk ma też zapłatę, gdy jest."""
    wiersz = conn.execute(
        "SELECT f.numer, f.rok, f.data_nabycia, f.data_wystawienia, f.produkt, f.jednostka, f.ilosc, "
        "f.cena_jednostkowa, f.wartosc_netto, f.stawka_zwrotu, f.kwota_zwrotu, f.wartosc_brutto, "
        "f.data_zaplaty, f.forma_zaplaty, f.rachunek_zaplaty, f.rolnik_id, f.klasa_jakosc, f.dokument_zaplaty, "
        "f.rodzaj, f.korygowana_id, f.przyczyna_korekty, f.wartosc_netto_przed, f.kwota_zwrotu_przed, "
        "f.dostawca_nazwa, f.dostawca_adres, f.po_zaplacie, f.data_przeplywu, f.rozliczenie_prawo, "
        "f.rozliczenie_dokument, f.rozliczenie_rachunek FROM faktura_rr f WHERE f.id = ?",
        (faktura_rr_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma faktury VAT RR o id={faktura_rr_id}.", kod="rr.brak_faktury")
    rolnik = _rolnik(conn, int(wiersz[15]))
    brutto = Decimal(str(wiersz[11]))
    identyfikator = " ".join(
        czesc
        for czesc in (f"NIP {rolnik[3]}" if rolnik[3] else "", f"PESEL {rolnik[2]}" if rolnik[2] else "")
        if czesc
    )
    zaplata: str | None = None
    if wiersz[12] is not None:
        if wiersz[13] == "gotowka":
            zaplata = f"Zapłata: gotówką dnia {wiersz[12]}."
        else:
            zaplata = f"Zapłata: przelewem dnia {wiersz[12]} na rachunek {wiersz[14]}."
            if wiersz[17] is not None:
                zaplata += f" Dokument zapłaty: {wiersz[17]}."
    tytul = "Faktura VAT RR"
    korekta_opis: str | None = None
    if wiersz[18] == "korekta":
        tytul = "Faktura VAT RR KOREKTA"
        pierwotna = conn.execute(
            "SELECT numer, data_wystawienia, ma_prawo_odliczenia FROM faktura_rr WHERE id = ?", (wiersz[19],)
        ).fetchone()
        zaplata = _zaplata_korekty(wiersz, pierwotna[2] == 1)
        netto_przed = Decimal(str(wiersz[21]))
        zwrot_przed = Decimal(str(wiersz[22]))
        netto_po = Decimal(str(wiersz[8]))
        zwrot_po = Decimal(str(wiersz[10]))
        korekta_opis = (
            f"Korekta faktury VAT RR nr {pierwotna[0]} z dnia {pierwotna[1]}. Wartość netto nabytych produktów rolnych: "
            f"przed korektą {netto_przed} zł, po korekcie {netto_po} zł, różnica {netto_po - netto_przed} zł. "
            f"Kwota zryczałtowanego zwrotu podatku: przed korektą {zwrot_przed} zł, po korekcie {zwrot_po} zł, "
            f"różnica {zwrot_po - zwrot_przed} zł."
            + (f" Przyczyna korekty: {wiersz[20]}." if wiersz[20] else "")
        )
    dane = rr_pdf.DaneRR(
        numer=str(wiersz[0]),
        data_nabycia=str(wiersz[2]),
        data_wystawienia=str(wiersz[3]),
        nabywca_nazwa=cfg.firma_nazwa,
        nabywca_adres=cfg.firma_adres,
        nabywca_nip=cfg.firma_nip,
        dostawca_nazwa=str(wiersz[23]),
        dostawca_adres=str(wiersz[24]),
        dostawca_identyfikator=identyfikator,
        produkt=str(wiersz[4]),
        klasa_jakosc=wiersz[16],
        jednostka=str(wiersz[5]),
        ilosc=str(wiersz[6]),
        cena_jednostkowa=str(wiersz[7]),
        wartosc_netto=str(wiersz[8]),
        stawka_zwrotu=f"{(Decimal(str(wiersz[9])) * 100).normalize():f} %".replace(".", ","),
        kwota_zwrotu=str(wiersz[10]),
        wartosc_brutto=str(wiersz[11]),
        wartosc_brutto_slownie=kwota_slownie(brutto),
        zaplata=zaplata,
        tytul=tytul,
        korekta=korekta_opis,
    )
    katalog = cfg.sciezka("biezace") / str(wiersz[1]) / "vat-rr"
    return rr_pdf.zbuduj_pdf(dane, katalog / f"{str(wiersz[0]).replace('/', '_')}.pdf")

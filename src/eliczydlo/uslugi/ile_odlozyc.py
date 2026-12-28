"""„Ile odłożyć” — rezerwa podatkowa przy wpłacie klienta i zestawienie
należne a wpłacone na dziś.

Funkcje tego modułu są CZYSTYM ODCZYTEM: czytają bazę i wołają wyłącznie
istniejące wyliczenia programu (`uslugi.podatki.dane_zaliczki`,
`jpk.dane.zbierz`, `uslugi.cit.zaliczka`, `podatki.wplaty`). Niczego nie
liczą drugi raz i nie otwierają żadnego połączenia sieciowego — ten sam
kontrakt co `uslugi.rozliczenie.platnosci_miesiaca`, z którego tu
korzysta ekran „Ile odłożyć” (okno, strona i CLI `podatki ile-odlozyc`).

## Co jest kwotą WPŁATY, a co kwotą MIESIĄCA

Z wpłaty klienta program umie powiedzieć DOKŁADNIE jedno: ile VAT-u
niesie faktura, którą ta wpłata rozlicza (`faktura_sprzedazy.vat`,
policzony przy wystawieniu). Zaliczka PIT i składka zdrowotna NIE DAJĄ
się uczciwie przypisać do pojedynczej wpłaty: przychód wchodzi do KPiR
z datą faktury, składka ma miesięczne minimum (432,54 zł w roku składkowym od 1.02.2026, za styczeń 2026 419,94 zł),
a zaliczka zaokrągla się do pełnych złotych — każde „przyrostowe”
dzielenie byłoby drugim silnikiem podatkowym albo zgadywaniem. Dlatego
rezerwa PIT i zdrowotnej jest tu kwotą ZA CAŁY MIESIĄC wpłaty, liczoną
tym samym silnikiem co zakładka Płatności, i ekran mówi to wprost.

## Braki danych to „nieznana”, nie zero

Składnik ma trzy stany: `kwota` (znana), `nieznana` (program odmawia z
powodem — brak profilu, brak stawek na rok, ryczałt, zmiana formy w
ciągu roku, brak zbiegu tytułów, wpłata bez dopasowanej faktury) i
`nie_dotyczy` (spółka nie płaci PIT ani składki zdrowotnej
przedsiębiorcy, JDG nie płaci zaliczek CIT). Zero pojawia się wyłącznie
tam, gdzie jest FAKTEM z rejestrów: pusty miesiąc VAT w rejestrach to
prawdziwe zero należnego, wpłata bez dopasowanej faktury to NIE jest
zero VAT-u.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from eliczydlo.bledy import KpirError, KsiegiError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.bank.dopasowanie import waluta_wyciagu
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import stawki as podatki_stawki
from eliczydlo.podatki import wplaty
from eliczydlo.podatki import zaliczki_sposob
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki
from eliczydlo.uslugi import zakupy_zagraniczne as uslugi_zakupy_zagraniczne
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi.okres_dzialalnosci import (
    sprawdz_okres_w_zakresie_dzialalnosci,
    tekst_po_zakonczeniu,
    tekst_skladki_po_zakonczeniu,
    zakonczenie_przed_okresem,
)

#: Odmowy silnika zaliczki/składki, które ekran pokazuje jako „nieznana”
#: z powodem. Każdy INNY wyjątek leci w górę nietknięty — ta sama
#: reguła co w `uslugi.podatki` (patrz komentarz przy liście kontrolnej
#: rozliczenia rocznego): ekran ma pokazać stan „nie wiem”, gdy domena
#: odmowę przewidziała, i spaść, gdy nie.
#: Odmowy nazywa kodami powodów (`eliczydlo.bledy`), nie klasami
#: imiennymi — ten sam świat co reszta programu.
#: Odmowy bramki zaliczek kwartalnych (`podatki.zaliczki_sposob.kwartalne_dopuszczone`): brak odpowiedzi
#: o wcześniejszej działalności, brak prawa do kwartalnych, nieznany przychód albo kurs do limitu.
#: PIT jest „nieznana”, a składka zdrowotna nie zależy od sposobu wpłat, więc liczy się osobno.
_KODY_BRAMKI_KWARTALNEJ: frozenset[str] = frozenset(
    {
        "podatki.zaliczki_kwartalne_brak_odpowiedzi",
        "podatki.zaliczki_kwartalne_niedozwolone",
        "podatki.przychod_roku_nieznany",
        # Przychód roku bez profilu na jego koniec: bramka nie wie, czy sprzedaż brutto, czy KPiR netto wchodzi do limitu.
        "podatki.maly_podatnik_brak_profilu_roku",
        "podatki.maly_podatnik_brak_kursu",
    }
)
#: Odmowy stawek i danych (rok bez modułu stawek, brak reguły, okres ubezpieczenia, forma, MZP). Przy nich
#: składki nie wolno wziąć z reguły innego roku: rejestr zna stawki bez daty końca, więc PIT i składka są „nieznana”.
_KODY_NIEZNANEJ: frozenset[str] = _KODY_BRAMKI_KWARTALNEJ | frozenset(
    {
        "podatki.brak_stawek_dla_roku",
        "podatki.koniec_tytulu_rozjazd",
        "podatki.brak_reguly",
        "podatki.forma_opodatkowania_nieobslugiwana",
        "podatki.brak_okresu_ubezpieczenia",
        "podatki.zakres_skladek_nieobslugiwany",
        "podatki.podstawa_mzp_brak",
    }
)
#: Odmowy należnego VAT, które wiersz zestawienia pokazuje jako „nieznana” z powodem. Obniżenie art. 108d liczone
#: z innego P_51 (np. po późnej fakturze) trzeba wpisać ponownie; PIT, składka i CIT z niego nie zależą.
_KODY_NIEZNANEJ_VAT: frozenset[str] = frozenset({jpk_dane.KOD_OBNIZENIE_NIEAKTUALNE})
_KODY_NIEZNANEJ_CIT: frozenset[str] = frozenset(
    {
        "podatki.profil_cit_nieustalony",
        "podatki.cit_nkup_limitu_nieaktualny",
        "podatki.cit_dzien_poza_okresem",
        "podatki.cit_brak_potwierdzenia_stawki",
        "podatki.cit_status_niepotwierdzony_na_rok",
        "podatki.cit_kurs_nie_z_dnia_przepisu",
        "podatki.cit_forma_ryczalt",
        "podatki.cit_brak_odpowiedzi_art38ae",
        "podatki.cit_brak_danych_roku_poprzedniego",
        "podatki.cit_brak_kursu_art38ae",
        "podatki.cit_kurs_nie_z_dnia_art38ae",
        "podatki.cit_art38ae_poza_programem",
        "podatki.cit_stawka_bilansowa_nieustalona",
        "podatki.cit_wplata_na_granicy_okresow",
        "podatki.cit_zyski_kapitalowe",
        "podatki.cit_rozpoczynajacy_poza_rokiem",
        *ksiegi_zamkniecie.KODY_ODMOWY_PRZYCHODU_CIT,
    }
)

Status = Literal["kwota", "nieznana", "nie_dotyczy"]

_OKRES = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
_POWOD_BEZ_FAKTURY = "wpłata nie jest dopasowana do żadnej faktury sprzedaży"
#: Spółka cywilna nie płaci PIT ani składki zdrowotnej: płacą je wspólnicy według udziałów.
_POWOD_PIT_WSPOLNIKOW = (
    "spółka cywilna nie płaci PIT ani składki zdrowotnej — płacą je wspólnicy według "
    "udziałów (art. 8 ust. 1 ustawy o PIT)"
)
#: Miesiące płatności zaliczki kwartalnej (art. 44 ustawy o PIT) w miejscowniku, tak jak wpisuje je
#: zdanie o powodzie. Klucz to miesiąc końca kwartału.
_MIESIAC_PLATNOSCI_KWARTALU = {3: "marcu", 6: "czerwcu", 9: "wrześniu", 12: "grudniu"}
_POWOD_KWARTALNEJ_ZALICZKI_PIT = (
    "zaliczka PIT jest kwartalna i płatna w {miesiac} za cały kwartał; ten miesiąc nie ma "
    "zaliczki do wpłaty, a program nie rozbija kwartału na miesiące"
)


@dataclass(frozen=True)
class Skladnik:
    """Jedna kwota zestawienia albo jej brak z powodem.

    `powod` jest niepusty WYŁĄCZNIE przy statusie innym niż `kwota` —
    to zdanie dla właściciela („dlaczego nie widzę liczby”), nie
    opis pozycji."""

    status: Status
    kwota: Decimal | None
    powod: str

    @classmethod
    def kwota_z(cls, kwota: Decimal) -> "Skladnik":
        return cls(status="kwota", kwota=kwota, powod="")

    @classmethod
    def nieznana(cls, powod: str) -> "Skladnik":
        return cls(status="nieznana", kwota=None, powod=powod)

    @classmethod
    def nie_dotyczy(cls, powod: str) -> "Skladnik":
        return cls(status="nie_dotyczy", kwota=None, powod=powod)

    def napis(self) -> str:
        """Gotowy napis do komórki: kwota, „—” albo „nie dotyczy”.
        Zero wypisuje się jak każda kwota — jest twierdzeniem z
        rejestrów, myślnik jest brakiem wiedzy."""
        if self.status == "kwota":
            assert self.kwota is not None
            return f"{formatuj_kwote(self.kwota)} zł"
        if self.status == "nie_dotyczy":
            return "nie dotyczy"
        return "—"


def _zsumuj(skladniki: tuple[Skladnik, ...]) -> Skladnik:
    """Suma składników: liczona tylko wtedy, gdy żaden nie jest
    „nieznana” — suma z nieznanym składnikiem nie jest sumą („VAT + 0”
    twierdziłoby, że nieznany składnik wynosi zero). „Nie dotyczy”
    wchodzi jako prawdziwe zero tego podmiotu."""
    for s in skladniki:
        if s.status == "nieznana":
            return Skladnik.nieznana(s.powod)
    suma = sum((s.kwota for s in skladniki if s.kwota is not None), Decimal("0"))
    return Skladnik.kwota_z(suma)


def _pierwszy_dzien(okres: str) -> date:
    return date(int(okres[:4]), int(okres[5:7]), 1)


def _ostatni_dzien(okres: str) -> date:
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])


# ---------------------------------------------------------------------
# Rezerwa przy wpłatach klienta za miesiąc
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class WierszWplatyKlienta:
    """Jeden wiersz wpłat klienta miesiąca: wpłaty jednej faktury sprzedaży
    (suma w `kwota_tekst`) albo jedna wpłata bez dopasowania do faktury.

    `vat` to kwota VAT tej faktury — dokładnie ta sama liczba, którą
    program policzył przy wystawieniu, nigdy podział brutto „z głowy”.
    Liczy się raz na fakturę, nie raz na wpłatę. `faktura` jest pusta,
    gdy wpłata nie ma dopasowania (wtedy `vat` jest `None` i `powod_vat`
    mówi dlaczego). Kwoty jako `Decimal`: okno i strona biorą
    `vat_tekst`/`kwota_tekst`, których nie wolno im liczyć (reguła 3
    testu architektury)."""

    pozycja_id: int
    data: str
    kwota_tekst: str
    faktura: str
    vat_tekst: str
    vat: Decimal | None
    powod_vat: str


@dataclass(frozen=True)
class DaneIleOdlozyc:
    """Komplet ekranu „Ile odłożyć” za miesiąc: wpłaty klientów z VAT-em
    per wpłata, rezerwa miesiąca (VAT, PIT, zdrowotna) i uwagi.

    `pit`/`zdrowotna` są kwotami ZA CAŁY miesiąc (`uwagi` niesie to
    zdanie); `vat` sumuje VAT faktur wpłaconych w miesiącu i jest
    „nieznana”, gdy CHOĆ JEDNA faktura jest wpłacona częściowo, nadpłacona
    albo wpłata nie ma dopasowania — suma z nieznanym składnikiem nie jest
    sumą. `razem` łączy trzy składniki i znika w „—”, gdy którykolwiek jest
    nieznany."""

    okres: str
    wplaty: tuple[WierszWplatyKlienta, ...]
    vat: Skladnik
    pit: Skladnik
    zdrowotna: Skladnik
    razem: Skladnik
    uwagi: tuple[str, ...]


def _kwota_wplaty_tekst(kwota: Decimal, waluta: str | None) -> str:
    """Kwota wpływu z kodem jej waluty. „zł” tylko dla PLN: rachunek bez waluty w kartotece to
    „nieznana”, a nie złotówki (program nie zgaduje PLN, migracja 0026)."""
    if waluta is None:
        return f"{formatuj_kwote(kwota)} (waluta rachunku nieznana)"
    if waluta == "PLN":
        return f"{formatuj_kwote(kwota)} zł"
    return f"{formatuj_kwote(kwota)} {waluta}"


def _wiersz_bez_faktury(w: sqlite3.Row, waluta: str | None) -> WierszWplatyKlienta:
    """Wpłata bez dopasowanej faktury: VAT nie wiadomo, bo nie wiadomo, z czego."""
    return WierszWplatyKlienta(
        pozycja_id=int(w["id"]),
        data=str(w["data_waluty"]),
        kwota_tekst=_kwota_wplaty_tekst(Decimal(str(w["kwota"])), waluta),
        faktura="",
        vat_tekst="—",
        vat=None,
        powod_vat=_POWOD_BEZ_FAKTURY,
    )


def _wiersz_faktury(wplaty: list[sqlite3.Row], waluty: dict[int, str | None]) -> WierszWplatyKlienta:
    """Faktura z jej wpłatami miesiąca. Kwota to SUMA wpłat za nią, a VAT
    faktury jest pewny tylko wtedy, gdy ta suma równa się brutto faktury.
    Wpłata częściowa albo nadpłata to „nieznana” z powodem: VAT proporcjonalny
    do wpłaty byłby drugim silnikiem podatkowym. Wpłaty z rachunku w innej
    walucie niż złote albo z rachunku bez waluty nie są sumowane ze złotymi."""
    pierwsza = wplaty[0]
    suma = sum((Decimal(str(w["kwota"])) for w in wplaty), Decimal("0"))
    numer = str(pierwsza["numer"]) if pierwsza["numer"] else ""
    waluty_wplat = {waluty[int(w["id"])] for w in wplaty}
    wielowalutowe = len(waluty_wplat) > 1
    waluta_wplat = next(iter(waluty_wplat)) if not wielowalutowe else None
    kwota_tekst = "—" if wielowalutowe else _kwota_wplaty_tekst(suma, waluta_wplat)
    vat: Decimal | None
    powod = ""
    if pierwsza["waluta"] not in (None, "", "PLN"):
        # Kwota VAT jest w walucie faktury, a wpłata z wyciągu w złotych: ich
        # zrównanie liczbowe nic nie dowodzi, więc VAT nie jest pewny.
        vat = None
        powod = f"faktura {numer} jest w walucie {pierwsza['waluta']}, nie w złotych"
    elif wielowalutowe:
        vat = None
        powod = f"wpłaty za fakturę {numer} przyszły z rachunków w różnych walutach"
    elif waluta_wplat != "PLN":
        vat = None
        if waluta_wplat is None:
            powod = f"wpłata za fakturę {numer} jest z rachunku bez waluty w kartotece"
        else:
            powod = f"wpłata za fakturę {numer} jest z rachunku w walucie {waluta_wplat}, nie w złotych"
    elif pierwsza["vat"] in (None, "") or pierwsza["brutto"] in (None, ""):
        vat = None
        powod = "dopasowana faktura nie ma kwoty VAT"
    elif Decimal(str(pierwsza["brutto"])) != suma:
        vat = None
        brutto = Decimal(str(pierwsza["brutto"]))
        powod = (
            f"wpłaty za fakturę {numer} w tym miesiącu dają "
            f"{formatuj_kwote(suma)} zł, a jej brutto to "
            f"{formatuj_kwote(brutto)} zł; VAT z faktury liczy się dopiero, "
            "gdy wpłaty pokrywają ją w całości"
        )
    else:
        vat = Decimal(str(pierwsza["vat"]))
    liczba = len(wplaty)
    return WierszWplatyKlienta(
        pozycja_id=int(pierwsza["id"]),
        data=max(str(w["data_waluty"]) for w in wplaty),
        kwota_tekst=kwota_tekst,
        faktura=numer if liczba == 1 else f"{numer}, wpłat: {liczba}",
        vat_tekst=f"{formatuj_kwote(vat)} zł" if vat is not None else "—",
        vat=vat,
        powod_vat=powod,
    )


@dataclass(frozen=True)
class _Pominiete:
    """Wpływy wyciągu miesiąca, które NIE wchodzą do rezerwy, z powodem. Liczba
    i suma idą do uwagi, żeby właściciel widział kwotę wyłączoną z rezerwy. Suma to
    tylko złote (PLN); wpływy w walucie obcej albo bez waluty są liczone osobno, bez sumy."""

    oznaczone: int
    oznaczone_kwota: Decimal
    oznaczone_bez_sumy: int
    zakupowe: int


def _wplaty_klientow(
    conn: sqlite3.Connection, okres: str
) -> tuple[tuple[WierszWplatyKlienta, ...], Skladnik, _Pominiete]:
    """Wpływy miesiąca z `wyciag_pozycja`, zebrane w wiersze PO FAKTURZE, i VAT
    tych faktur. Zwraca `(wiersze, składnik sumy VAT, liczba wpływów
    oznaczonych w wyciągu jako „brak dopasowania”)`. Oznaczone wpływy nie są
    wpłatami klientów: pomijane w wierszach i w rezerwie.

    Wiersz to faktura, nie pojedyncza wpłata, więc VAT faktury wchodzi do sumy
    raz, choćby za nią były dwie wpłaty (zaliczka i reszta)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT w.id, w.data_waluty, w.kwota, w.faktura_sprzedazy_id,
               w.faktura_zakupu_id, w.rachunek_wlasny,
               f.numer, f.vat, f.brutto, f.waluta,
               EXISTS (SELECT 1 FROM wyciag_pozycja_bez_dopasowania AS b
                        WHERE b.pozycja_id = w.id) AS brak_dopasowania,
               EXISTS (SELECT 1 FROM wyciag_pozycja_przypisanie AS a
                        WHERE a.pozycja_id = w.id) AS rozdzielona
          FROM wyciag_pozycja AS w
          LEFT JOIN faktura_sprzedazy AS f ON f.id = w.faktura_sprzedazy_id
         WHERE substr(w.data_waluty, 1, 7) = ?
         ORDER BY w.data_waluty, w.id
        """,
        (okres,),
    ).fetchall()
    # Waluta wyciągu to waluta rachunku własnego z kartoteki (`bank.dopasowanie.waluta_wyciagu`),
    # nie złotówki: bez wpisu w kartotece `None`, a kwota pokazywana jest bez zdania „zł”.
    waluty = {int(w["id"]): waluta_wyciagu(conn, str(w["rachunek_wlasny"])) for w in wiersze}
    # Filtr „wpływ” w PYTHONIE, nie w SQL: `kwota` to TEXT, a SQLite
    # porównuje napis z liczbą zawsze na korzyść napisu ("−500" > 0
    # wyszłoby prawdą). Dokładną decyzję bierze Decimal, jak w
    # `bank.dopasowanie.dopasuj_pozycje`.
    wiersze = [w for w in wiersze if Decimal(str(w["kwota"])) > 0]
    oznaczone = [w for w in wiersze if w["brak_dopasowania"]]
    oznaczone_pln = [w for w in oznaczone if waluty[int(w["id"])] == "PLN"]
    # Wpływ dopasowany do faktury ZAKUPU (zwrot od dostawcy, korekta) nie jest
    # wpłatą klienta: nie ma faktury sprzedaży, więc bez tego filtru zgasiłby
    # „razem” z powodem „nie jest dopasowana do faktury sprzedaży”.
    zakupowe = [w for w in wiersze if w["faktura_zakupu_id"] is not None]
    wiersze = [
        w
        for w in wiersze
        if not w["brak_dopasowania"] and w["faktura_zakupu_id"] is None and not w["rozdzielona"]
    ]
    # Wpłata rozdzielona na faktury (`bank.dopasowanie.rozdziel_wplate`) nie ma FK na pozycji, ale każdy przydział
    # to wpłata konkretnej faktury: wchodzi jako wiersz tej faktury z kwotą przydziału, nie jako wpłata bez faktury.
    przydzialy = conn.execute(
        """
        SELECT w.id, w.data_waluty, printf('%.2f', a.kwota_grosze / 100.0) AS kwota,
               a.faktura_sprzedazy_id, f.numer, f.vat, f.brutto, f.waluta,
               0 AS brak_dopasowania
          FROM wyciag_pozycja_przypisanie AS a
          JOIN wyciag_pozycja AS w ON w.id = a.pozycja_id
          JOIN faktura_sprzedazy AS f ON f.id = a.faktura_sprzedazy_id
         WHERE substr(w.data_waluty, 1, 7) = ?
         ORDER BY w.data_waluty, w.id, a.id
        """,
        (okres,),
    ).fetchall()
    wiersze = [*wiersze, *przydzialy]
    po_fakturze: dict[int, list[sqlite3.Row]] = {}
    for w in wiersze:
        if w["faktura_sprzedazy_id"] is not None:
            po_fakturze.setdefault(int(w["faktura_sprzedazy_id"]), []).append(w)

    gotowe: list[WierszWplatyKlienta] = []
    widziane: set[int] = set()
    for w in wiersze:
        if w["faktura_sprzedazy_id"] is None:
            gotowe.append(_wiersz_bez_faktury(w, waluty[int(w["id"])]))
            continue
        faktura_id = int(w["faktura_sprzedazy_id"])
        if faktura_id not in widziane:
            widziane.add(faktura_id)
            gotowe.append(_wiersz_faktury(po_fakturze[faktura_id], waluty))

    suma_vat = Decimal("0")
    powod_nieznanej = ""
    for wiersz in gotowe:
        if wiersz.vat is None:
            powod_nieznanej = powod_nieznanej or wiersz.powod_vat
        else:
            suma_vat += wiersz.vat
    # Brak wpłat w miesiącu to też znany wynik: żadna wpłata nie niesie VAT-u
    # do odłożenia, zero jest faktem z wyciągów.
    pominiete = _Pominiete(
        oznaczone=len(oznaczone),
        oznaczone_kwota=sum(
            (Decimal(str(w["kwota"])) for w in oznaczone_pln), Decimal("0")
        ),
        oznaczone_bez_sumy=len(oznaczone) - len(oznaczone_pln),
        zakupowe=len(zakupowe),
    )
    if powod_nieznanej:
        return tuple(gotowe), Skladnik.nieznana(powod_nieznanej), pominiete
    return tuple(gotowe), Skladnik.kwota_z(suma_vat), pominiete


def _zaliczka_ryczaltu_kwartalu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> Skladnik | None:
    """Zaliczka ryczałtu za kwartał w miesiącu 3 po końcu działalności, `None`, gdy okres takiej zaliczki nie niesie.
    Kwotę liczy ta sama usługa co Płatności, więc rezerwa i ekran pokazują tę samą liczbę."""
    if int(okres[5:7]) % 3 != 0:
        return None
    dzien = podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
    profil = podatki_profil.na_dzien_albo_brak(conn, dzien)
    if profil is None or profil.forma_opodatkowania != "ryczalt":
        return None
    if not uslugi_ryczalt.wplaty_kwartalne(conn, miesiac=okres):
        return None
    try:
        kwartalna = uslugi_ryczalt.zaliczka_kwartalna(
            cfg, conn, rok=int(okres[:4]), kwartal=int(okres[5:7]) // 3, kurs_euro=None
        )
    except (PodatkiError, NieprawidloweDaneError, KpirError) as blad:
        return Skladnik.nieznana(str(blad))
    return Skladnik.kwota_z(kwartalna.zaliczka)


def _skladka_bez_zaliczki(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> Skladnik:
    """Składka zdrowotna za `okres`, wołana TYLKO przy odmowie bramki zaliczek kwartalnych (`_KODY_BRAMKI_KWARTALNEJ`).
    Liczy ją ta sama funkcja co zaległości (`skladka_za_miesiac_wg_profilu`) od własnej podstawy, więc rezerwa i
    zaległości pokazują tę samą kwotę. Rok bez modułu stawek to odmowa, nie kwota. Odmowa składki wraca jako
    „nieznana” z powodem, a nie jako zero."""
    try:
        # Rok bez modułu stawek nie ma składki: reguła rejestru bez daty końca dałaby kwotę z innego roku.
        podatki_stawki.pobierz_modul_stawek(int(okres[:4]))
        skladka = podatki_deklaracja.skladka_za_miesiac_wg_profilu(
            conn, okres, od_dzialalnosci=cfg.data_rozpoczecia
        ).skladka
    except (PodatkiError, NieprawidloweDaneError) as blad:
        if blad.kod not in _KODY_NIEZNANEJ:
            raise
        return Skladnik.nieznana(str(blad))
    return Skladnik.kwota_z(skladka)


def _pit_i_zdrowotna_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    prowadzi_ksiegi: bool,
    sp_cywilna: bool,
) -> tuple[Skladnik, Skladnik, bool]:
    """`(zaliczka PIT, składka zdrowotna, zaliczka kwartalna?)` za miesiąc — kwoty z tego
    samego źródła co zakładka Płatności (`dane_zaliczki`). Przed
    liczeniem sprawdzany jest profil: silnik ma zachowany fallback
    „brak profilu → liniowy”, ale rezerwa ma odpowiedzieć „nieznana”
    zamiast zgadywać stawkę podatnika.

    Zaliczka kwartalna jest płatna tylko w miesiącu końca kwartału. W pozostałych
    miesiącach silnik daje 0, a to nie jest rezerwa, więc PIT jest „nieznana” z powodem."""
    if sp_cywilna:
        return (
            Skladnik.nie_dotyczy(_POWOD_PIT_WSPOLNIKOW),
            Skladnik.nie_dotyczy(_POWOD_PIT_WSPOLNIKOW),
            False,
        )
    if prowadzi_ksiegi:
        return (
            Skladnik.nie_dotyczy(
                "spółka nie płaci zaliczki PIT-36L ani składki zdrowotnej "
                "przedsiębiorcy — jej podatkiem dochodowym jest CIT"
            ),
            Skladnik.nie_dotyczy(
                "składkę zdrowotną płaci osoba fizyczna prowadząca "
                "działalność, nie spółka"
            ),
            False,
        )
    try:
        koniec_dzialalnosci = zakonczenie_przed_okresem(cfg, conn, okres)
    except KpirError as blad:
        return Skladnik.nieznana(str(blad)), Skladnik.nieznana(str(blad)), False
    if koniec_dzialalnosci is not None:
        if uslugi_podatki.pit_kwartal_po_zakonczeniu(cfg, conn, okres) is None:
            # Za miesiąc po końcu działalności PIT i składka to prawdziwe zero, nie brak wiedzy: nic nie należy.
            zdanie = tekst_po_zakonczeniu(koniec_dzialalnosci, okres)
            zaliczka_ryczaltu = _zaliczka_ryczaltu_kwartalu(cfg, conn, okres)
            if zaliczka_ryczaltu is None:
                return Skladnik.nie_dotyczy(zdanie), Skladnik.nie_dotyczy(zdanie), False
            zdanie_skladki = tekst_skladki_po_zakonczeniu(koniec_dzialalnosci, okres)
            return zaliczka_ryczaltu, Skladnik.nie_dotyczy(zdanie_skladki), False
        # Miesiąc 3 kwartału niesie zaliczkę za kwartał, a składki za ten miesiąc nie ma.
        zdanie_skladki = tekst_skladki_po_zakonczeniu(koniec_dzialalnosci, okres)
        try:
            dane = uslugi_podatki.dane_zaliczki(
                cfg, conn, koniec_dzialalnosci.strftime("%Y-%m")
            ).wynik
        except (PodatkiError, NieprawidloweDaneError) as blad:
            if blad.kod not in _KODY_NIEZNANEJ:
                raise
            return Skladnik.nieznana(str(blad)), Skladnik.nie_dotyczy(zdanie_skladki), True
        return (
            Skladnik.kwota_z(uslugi_podatki.zaliczka_kwartalu_po_zakonczeniu(dane)),
            Skladnik.nie_dotyczy(zdanie_skladki),
            True,
        )
    try:
        podatki_profil.obowiazujacy(
            conn, podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
        )
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        return Skladnik.nieznana(str(blad)), Skladnik.nieznana(str(blad)), False
    if _forma_ryczalt(cfg, conn, okres):
        return _pit_i_skladka_ryczaltu(cfg, conn, okres)
    try:
        wynik = uslugi_podatki.dane_zaliczki(cfg, conn, okres).wynik
    except (PodatkiError, NieprawidloweDaneError) as blad:
        if blad.kod not in _KODY_NIEZNANEJ:
            raise
        if blad.kod in _KODY_BRAMKI_KWARTALNEJ:
            return Skladnik.nieznana(str(blad)), _skladka_bez_zaliczki(cfg, conn, okres), False
        return Skladnik.nieznana(str(blad)), Skladnik.nieznana(str(blad)), False
    # Sposób z dnia, którym rozstrzyga się profil okresu (jak forma), a nie z 1. dnia miesiąca:
    # start w połowie miesiąca nie ma profilu z 1. dnia i wtedy wyszłaby miesięczna stawka.
    sposob = zaliczki_sposob.sposob_na_dzien(
        conn, podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
    )
    kwartalna = sposob == zaliczki_sposob.SPOSOB_KWARTALNE
    if kwartalna and not zaliczki_sposob.koniec_kwartalu(okres):
        miesiac_platnosci = _MIESIAC_PLATNOSCI_KWARTALU[((int(okres[5:7]) - 1) // 3 + 1) * 3]
        pit = Skladnik.nieznana(_POWOD_KWARTALNEJ_ZALICZKI_PIT.format(miesiac=miesiac_platnosci))
    else:
        pit = Skladnik.kwota_z(wynik.zaliczka_biezaca)
    return pit, Skladnik.kwota_z(wynik.skladka_zdrowotna), kwartalna


def _forma_ryczalt(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    """Czy profil okresu to ryczałt. Wtedy PIT i składka idą z tych samych funkcji co Płatności, a nie z silnika
    zaliczki PIT, który ryczałtu nie liczy."""
    profil = podatki_profil.na_dzien_albo_brak(
        conn, podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
    )
    return profil is not None and profil.forma_opodatkowania == "ryczalt"


def _pit_i_skladka_ryczaltu(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[Skladnik, Skladnik, bool]:
    """Rezerwa ryczałtowca: zaliczka PIT-28 i składka zdrowotna z tych samych funkcji co zakładka Płatności
    (`uslugi.rozliczenie.zaliczka_ryczaltu`, `skladka_zdrowotna_jdg`), więc kwoty się nie rozjadą. W miesiącu 1 i 2
    kwartału zaliczki nie ma (`None`): PIT jest „nieznana” ze zdaniem o płatności kwartalnej."""
    zaliczka = uslugi_rozliczenie.zaliczka_ryczaltu(cfg, conn, okres, termin="", odbiorca="", rachunek="")
    if zaliczka is None:
        miesiac = _MIESIAC_PLATNOSCI_KWARTALU[((int(okres[5:7]) - 1) // 3 + 1) * 3]
        pit = Skladnik.nieznana(_POWOD_KWARTALNEJ_ZALICZKI_PIT.format(miesiac=miesiac))
        kwartalna = True
    elif zaliczka.kwota is None:
        pit = Skladnik.nieznana(zaliczka.powod_braku_kwoty)
        kwartalna = zaliczka.kwartalna
    else:
        pit = Skladnik.kwota_z(zaliczka.kwota)
        kwartalna = zaliczka.kwartalna
    # Dzień jak w karcie Wyliczeń ryczałtu: składka z ewidencji ryczałtu liczy się za miesiąc, nie za dzień odczytu.
    skladka_kwota, powod = uslugi_rozliczenie.skladka_zdrowotna_jdg(
        cfg, conn, okres, _ostatni_dzien(okres), None, ""
    )
    skladka = Skladnik.nieznana(powod) if skladka_kwota is None else Skladnik.kwota_z(skladka_kwota)
    return pit, skladka, kwartalna


def _skladka_ryczaltu_zestawienia(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, do_m: int) -> Skladnik:
    """Składka zdrowotna ryczałtowca w zestawieniu: suma miesięcy z tej samej funkcji co Płatności. Odmowa miesiąca
    czyni cały wiersz „nieznaną”. Po końcu działalności składki za miesiąc nie ma (zero), tak jak w `_skladka_miesiaca`."""
    suma = Decimal("0")
    for okres in _miesiace_zakresu(cfg, conn, rok, do_m):
        if zakonczenie_przed_okresem(cfg, conn, okres) is not None:
            continue
        kwota, powod = uslugi_rozliczenie.skladka_zdrowotna_jdg(
            cfg, conn, okres, _ostatni_dzien(okres), None, ""
        )
        if kwota is None:
            return Skladnik.nieznana(f"{powod} (przy liczeniu miesiąca {okres})")
        suma += kwota
    return Skladnik.kwota_z(suma)


def sprawdz_okres(okres: str) -> None:
    """Okres ekranu musi mieć postać RRRR-MM. Napis w innym kształcie
    (np. „2026-3”) porównany jako tekst daje puste wpłaty i zero VAT-u
    tam, gdzie wpłaty są, więc odmowa zamiast zgadywania."""
    if not _OKRES.fullmatch(okres):
        raise NieprawidloweDaneError(
            f"Okres {okres!r} nie ma postaci RRRR-MM.",
            kod="ile_odlozyc.okres_niepoprawny",
        )


def ile_odlozyc(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzisiaj: date | None = None,
) -> DaneIleOdlozyc:
    """Rezerwa podatkowa za miesiąc `okres` ('RRRR-MM') — „z wpłat
    klientów odłóż…”. Czysty odczyt, bez sieci.

    Kwoty miesiąca pochodzą wyłącznie z wyliczeń, które program już
    robi dla zakładki Płatności i kroków 4/6 rozliczenia; wpłaty
    klienta czytane są z wyciągów (`wyciag_pozycja`, wpływy). `dzisiaj`
    (domyślnie dziś) służy tylko opisowi „szacunek na dzień” — kwoty
    miesiąca od daty nie zależą."""
    sprawdz_okres(okres)
    dzis = dzisiaj if dzisiaj is not None else date.today()
    prowadzi_ksiegi = ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    sp_cywilna = uslugi_spolka.jest_spolka_cywilna(cfg)
    if not prowadzi_ksiegi:
        sprawdz_okres_w_zakresie_dzialalnosci(cfg, okres)

    wplaty_klientow, vat, pominiete = _wplaty_klientow(conn, okres)
    pit, zdrowotna, kwartalna = _pit_i_zdrowotna_miesiaca(
        cfg, conn, okres, prowadzi_ksiegi=prowadzi_ksiegi, sp_cywilna=sp_cywilna
    )
    razem = _zsumuj((vat, pit, zdrowotna))

    uwagi = [
        "Kwoty liczone z bieżącej treści księgi i rejestrów VAT na "
        f"{dzis.isoformat()} — dla miesiąca niezamkniętego to szacunek."
    ]
    if prowadzi_ksiegi:
        uwagi.append(
            "Zaliczka CIT nie jest rezerwą przy wpłacie — liczy się "
            "narastająco w zestawieniu rocznym poniżej."
        )
    elif not sp_cywilna:
        uwagi.append(
            "PIT i składka zdrowotna to kwoty ZA CAŁY miesiąc wyliczone "
            "przez program: przy kilku wpłatach w miesiącu nie sumuje "
            "się ich po wierszach."
        )
    if kwartalna:
        uwagi.append(
            "PIT przy zaliczkach kwartalnych: zaliczka jest płatna w marcu, czerwcu, wrześniu "
            "i grudniu i wtedy obejmuje cały kwartał. W pozostałych miesiącach PIT jest "
            "„nieznana”, a nie zero."
        )
    bez_pewnego_vat = [w for w in wplaty_klientow if w.powod_vat]
    if bez_pewnego_vat:
        uwagi.append(
            f"Pozycje bez pewnej kwoty VAT: {len(bez_pewnego_vat)}. Pod tabelą "
            "jest powód pierwszej z nich. Wpłata częściowa albo nadpłata zostaje "
            "„nieznana”, aż faktura zostanie opłacona w całości w tym miesiącu; "
            "faktura w walucie obcej zostaje „nieznana” bez względu na wpłaty."
        )
    oznaczone_pln = pominiete.oznaczone - pominiete.oznaczone_bez_sumy
    if oznaczone_pln:
        uwagi.append(
            f"Wpływy oznaczone w wyciągu jako „brak dopasowania” do faktury: "
            f"{oznaczone_pln} na kwotę "
            f"{formatuj_kwote(pominiete.oznaczone_kwota)} zł. Nie są wpłatami "
            "klientów i nie wchodzą do rezerwy."
        )
    if pominiete.oznaczone_bez_sumy:
        uwagi.append(
            f"Wpływy oznaczone jako „brak dopasowania” z rachunku w walucie obcej albo bez waluty "
            f"w kartotece: {pominiete.oznaczone_bez_sumy}. Kwoty nie są sumowane ze złotymi "
            "i nie wchodzą do rezerwy."
        )
    if not wplaty_klientow:
        uwagi.append(
            "Brak wpłat klientów w tym miesiącu: sprawdź, czy wyciąg za ten "
            "miesiąc został zaimportowany. Zero VAT-u z wyciągów to wynik tylko wtedy, "
            "gdy wyciąg pokrywa cały miesiąc."
        )
    if pominiete.zakupowe:
        uwagi.append(
            f"Wpływy dopasowane do faktury zakupu: {pominiete.zakupowe}. Nie są "
            "wpłatami klientów i nie wchodzą do rezerwy."
        )
    return DaneIleOdlozyc(
        okres=okres,
        wplaty=wplaty_klientow,
        vat=vat,
        pit=pit,
        zdrowotna=zdrowotna,
        razem=razem,
        uwagi=tuple(uwagi),
    )


# ---------------------------------------------------------------------
# Należne a wpłacone w roku
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class WierszZestawienia:
    """Jedna pozycja zestawienia „należne a wpłacone na dziś” (VAT, PIT,
    zdrowotna, CIT): należne narastająco do `do_miesiaca`, wpłacone z
    ewidencji wpłat ZA miesiące roku i różnica ze znakiem.

    `roznica` = należne − wpłacone: dodatnia znaczy „brakuje”, ujemna
    „nadpłata”, zero „wyrównane”. Przy `nieznana`/`nie_dotyczy`
    `roznica` jest None i `roznica_tekst` odpowiada statusem."""

    nazwa: str
    nalezne: Skladnik
    wplacone: Decimal
    roznica_tekst: str
    roznica: Decimal | None

    def wplacone_tekst(self) -> str:
        return f"{formatuj_kwote(self.wplacone)} zł"


def _roznica(nalezne: Skladnik, wplacone: Decimal) -> tuple[str, Decimal | None]:
    """Napis różnicy ze znakiem i opisem — jedyna liczba tego ekranu,
    którą właściciel czyta jako polecenie („tyle jeszcze brakuje”)."""
    if nalezne.status != "kwota":
        return nalezne.napis(), None
    assert nalezne.kwota is not None
    roznica = nalezne.kwota - wplacone
    if roznica > 0:
        return f"brakuje {formatuj_kwote(roznica)} zł", roznica
    if roznica < 0:
        return f"nadpłata {formatuj_kwote(-roznica)} zł", roznica
    return "wyrównane", roznica


@dataclass(frozen=True)
class DaneZestawieniaRocznego:
    """Komplet zestawienia roku: cztery wiersze (VAT, PIT, zdrowotna,
    CIT) i opis, do którego miesiąca liczone są należne."""

    rok: int
    do_miesiaca: str
    wiersze: tuple[WierszZestawienia, ...]
    uwagi: tuple[str, ...]


def _zaliczka_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[Decimal, Decimal]:
    """`(zaliczka PIT, składka)` miesiąca — z odmowami przewidzianymi
    jako `NieznanaMiesiaca` (wyjątek wewnętrzny tej funkcji zbierania,
    nie klasa błędów programu: nie wychodzi poza moduł)."""
    try:
        podatki_profil.obowiazujacy(
            conn, podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
        )
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        raise _NieznanaMiesiaca(str(blad)) from blad
    try:
        koniec_dzialalnosci = zakonczenie_przed_okresem(cfg, conn, okres)
    except KpirError as blad:
        raise _NieznanaMiesiaca(str(blad)) from blad
    try:
        wynik = uslugi_podatki.dane_zaliczki(
            cfg, conn, okres if koniec_dzialalnosci is None else koniec_dzialalnosci.strftime("%Y-%m")
        ).wynik
    except (PodatkiError, NieprawidloweDaneError) as blad:
        # `brak_profilu` z `dane_zaliczki`: profil zaczyna się później niż start działalności, więc
        # `forma_na_dzien` pyta o miesiące przed nim. Kontrola na początku sprawdza tylko `okres`.
        if blad.kod not in _KODY_NIEZNANEJ and blad.kod != "podatki.brak_profilu":
            raise
        raise _NieznanaMiesiaca(str(blad)) from blad
    if koniec_dzialalnosci is None:
        return wynik.zaliczka_biezaca, wynik.skladka_zdrowotna
    # Miesiąc 3 kwartału po końcu (`_miesiace_zakresu`): zaliczka za kwartał, bez składki za ten miesiąc.
    return uslugi_podatki.zaliczka_kwartalu_po_zakonczeniu(wynik), Decimal("0")


def _zaliczka_miesiaca_albo_odmowa(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[Decimal, Decimal] | _NieznanaMiesiaca:
    """`_zaliczka_miesiaca`, a odmowa miesiąca wraca jako wartość, nie wyjątek, żeby zestawienie mogło ją
    przenieść do obu wierszy (PIT i składka) bez drugiego liczenia."""
    try:
        return _zaliczka_miesiaca(cfg, conn, okres)
    except _NieznanaMiesiaca as blad:
        return blad


def _skladka_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, wynik: tuple[Decimal, Decimal] | _NieznanaMiesiaca
) -> Decimal:
    """Składka zdrowotna miesiąca zestawienia z policzonej już zaliczki (`_zaliczka_miesiaca_albo_odmowa`). Odmowa
    bramki zaliczek kwartalnych jej nie zdejmuje: liczy się wtedy osobno, tak jak w rezerwie za miesiąc. Pozostałe
    odmowy (rok bez stawek, brak danych) zostają odmową także dla składki."""
    if not isinstance(wynik, _NieznanaMiesiaca):
        return wynik[1]
    blad = wynik
    if not isinstance(blad.__cause__, (PodatkiError, NieprawidloweDaneError)):
        raise blad
    if zakonczenie_przed_okresem(cfg, conn, okres) is not None:
        # Miesiąc 3 kwartału po końcu działalności: składki za niego nie ma.
        return Decimal("0")
    if blad.__cause__.kod not in _KODY_BRAMKI_KWARTALNEJ:
        raise blad
    skladka = _skladka_bez_zaliczki(cfg, conn, okres)
    if skladka.kwota is None:
        raise _NieznanaMiesiaca(skladka.powod) from blad
    return skladka.kwota


class _NieznanaMiesiaca(Exception):
    """Wewnętrzny sygnał odmowy dla jednego miesiąca zestawienia.
    Treść idzie 1:1 do `Skladnik.powod` wiersza."""


def _pit_miesiaca(wynik: tuple[Decimal, Decimal] | _NieznanaMiesiaca) -> Decimal:
    """Zaliczka PIT miesiąca z policzonej już pary; odmowa wraca wyjątkiem, który zbiera `_suma_pit_i_zdrowotnej`."""
    if isinstance(wynik, _NieznanaMiesiaca):
        raise wynik
    return wynik[0]


def _miesiace_zakresu(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, do_m: int) -> list[str]:
    """Miesiące roku `rok` włączone do należnych PIT/zdrowotnej: od początku działalności (w roku
    rozpoczęcia) do `do_m`. Miesiące sprzed działalności nie istnieją dla silnika zaliczki. Rok wcześniejszy niż
    rok rozpoczęcia daje pustą listę: należne zero jest wtedy faktem (działalność nie istniała), nie brakiem
    wiedzy. Po końcu działalności zostaje tylko miesiąc 3 kwartału z zaliczką za kwartał: za pozostałe miesiące
    po końcu silnik odmawia."""
    if cfg.data_rozpoczecia.year > rok:
        return []
    start = cfg.data_rozpoczecia.month if cfg.data_rozpoczecia.year == rok else 1
    okresy = [f"{rok}-{m:02d}" for m in range(start, do_m + 1)]
    try:
        return [
            okres
            for okres in okresy
            if zakonczenie_przed_okresem(cfg, conn, okres) is None
            or uslugi_podatki.pit_kwartal_po_zakonczeniu(cfg, conn, okres) is not None
        ]
    except KpirError:
        # Rozjazd daty końca: każdy miesiąc idzie do `_zaliczka_miesiaca`, które odmawia z obiema datami.
        return okresy


def _ryczalt_nalezny(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, do_m: int) -> Skladnik | None:
    """Zaliczki ryczałtu należne w roku `rok` do miesiąca `do_m`; `None`, gdy rok nie jest na ryczałcie. Przy
    wpłatach kwartalnych liczą się zakończone kwartały, przy miesięcznych miesiące. Po końcu działalności zostaje
    tylko kwartał zakończenia przy wpłatach kwartalnych."""
    if cfg.data_rozpoczecia.year > rok:
        return None
    start = cfg.data_rozpoczecia.month if cfg.data_rozpoczecia.year == rok else 1
    pierwszy = f"{rok}-{start:02d}"
    profil = podatki_profil.na_dzien_albo_brak(
        conn, podatki_profil.dzien_profilu_w_okresie(pierwszy, cfg.data_rozpoczecia)
    )
    if profil is None or profil.forma_opodatkowania != "ryczalt":
        return None
    suma = Decimal("0")
    okres = pierwszy
    try:
        kwartalne = uslugi_ryczalt.wplaty_kwartalne(conn, miesiac=pierwszy)
        for m in range(start, do_m + 1):
            okres = f"{rok}-{m:02d}"
            if not kwartalne:
                if zakonczenie_przed_okresem(cfg, conn, okres) is None:
                    suma += uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac=okres).zaliczka
            # Kwartał liczy się, gdy zaczyna się nie później niż w miesiącu zakończenia.
            elif m % 3 == 0 and zakonczenie_przed_okresem(cfg, conn, f"{rok}-{m - 2:02d}") is None:
                suma += uslugi_ryczalt.zaliczka_kwartalna(
                    cfg, conn, rok=rok, kwartal=m // 3, kurs_euro=None
                ).zaliczka
    except (PodatkiError, NieprawidloweDaneError, KpirError) as blad:
        return Skladnik.nieznana(f"{blad} (przy liczeniu miesiąca {okres})")
    return Skladnik.kwota_z(suma)


def _vat_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kwartalna: bool, po_koncu: bool
) -> tuple[Decimal | None, str]:
    """Należny VAT miesiąca `(kwota, "")` albo `(None, powód)`, gdy P_39 okresu jest nieznane. Metodę (`kwartalna`)
    rozstrzyga wołający `_vat_nalezny`, tak jak metodę Płatności. Podatnik kwartalny ma jedną należność za kwartał
    (art. 103 ust. 2 ustawy o VAT): P_51 deklaracji kwartalnej w ostatnim miesiącu kwartału, a w dwóch pierwszych zero."""
    if kwartalna:
        if int(okres[5:7]) % 3:
            return Decimal("0"), ""
        dane = jpk_dane.zbierz_kwartal(
            conn, okres, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, okres)
        ).kwartal_dane
    else:
        dane = jpk_dane.zbierz(
            conn, okres, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, okres)
        )
    # Po końcu działalności okres bez podatku należnego i bez korekt naliczonego w minus ma P_51 = 0 przy każdej
    # nadwyżce z poprzedniej deklaracji, więc nie wymaga P_39.
    if po_koncu and dane.p_38_podatek_nalezny <= 0 and dane.podatek_naliczony_okresu >= 0:
        return Decimal("0"), ""
    return jpk_dane.odczyt_lub_powod(
        lambda: jpk_dane.nalezny_vat_po_obnizeniu(conn, okres, dane.p_51_do_zaplaty)
    )


def _vat_nalezny(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, do_m: int) -> Skladnik:
    """Suma P_51 miesięcy styczeń..`do_m` — ta sama wielkość, którą
    pokazuje zakładka Płatności i krok 4/6. Puste rejestry miesiąca to
    prawdziwe zero należnego. Miesiąc z nieznanym P_39 czyni całą sumę nieznaną z jego powodem:
    suma z nieznanym składnikiem nie jest sumą. Okres bez obowiązku JPK_V7 nie wnosi nic, a bez profilu
    metoda (miesiąc albo kwartał) jest nieznana, więc jest odmowa zamiast miesięcznej liczby.

    Po zakończeniu działalności VAT liczy się dalej z rejestrów, jak w Płatnościach (faktura wystawiona po końcu,
    deklaracja za kwartał zakończenia), a status i metodę bierze się z miesiąca zakończenia, bo profil bywa
    zamknięty razem z firmą. Utrata zwolnienia (art. 113 ust. 5 ustawy o VAT) idzie torem miesięcznym, jak w
    Płatnościach. Status nieustalony to odmowa, a nie zero. Spółka nie ma profilu, więc jej odmowa wskazuje kartotekę
    statusu VAT spółki i niesie radę z `uslugi.vat_spolki`, a nie ekran profilu."""
    suma = Decimal("0")
    for m in range(1, do_m + 1):
        okres = f"{rok}-{m:02d}"
        ostatni = _ostatni_dzien(okres)
        if ostatni < cfg.data_rozpoczecia:
            continue
        try:
            koniec = zakonczenie_przed_okresem(cfg, conn, okres)
        except KpirError:
            # Rozjazd daty końca dotyczy PIT i składki; VAT liczy się dalej z profilu swojego miesiąca.
            koniec = None
        okres_profilu = okres if koniec is None else koniec.strftime("%Y-%m")
        status = uslugi_zwolnienie_vat.status_vat_na_dzien(cfg, conn, ostatni if koniec is None else koniec)
        if status == "nieustalony":
            if ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
                dzien = ostatni if koniec is None else koniec
                rada = uslugi_vat_spolki.rada_metody_jpk(cfg, conn, pierwszy=dzien, ostatni=dzien)
                raise PodatkiError(
                    f"Nie wiadomo, czy spółka była czynnym podatnikiem VAT w {okres}: żaden wpis kartoteki statusu "
                    f"VAT spółki nie obejmuje tego dnia. {rada}",
                    kod="ile_odlozyc.status_vat_nieustalony",
                )
            raise PodatkiError(
                f"Nie wiadomo, czy podatnik był czynny w {okres}: brak profilu obejmującego ten dzień. "
                "Uzupełnij profil w kartotece („Profile podatkowe”).",
                kod="ile_odlozyc.status_vat_nieustalony",
            )
        if status == "utrata":
            kwartalna = False
        else:
            if podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres_profilu, cfg.data_rozpoczecia) is False:
                continue
            kwartalna_z_profilu = podatki_profil.jpk_kwartalny(conn, okres_profilu, cfg.data_rozpoczecia)
            if kwartalna_z_profilu is None and ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
                pierwszy_d, ostatni_d = uslugi_vat_spolki.zakres_jpk(
                    okres_profilu, kwartalna=True, od_dzialalnosci=cfg.data_rozpoczecia
                )
                rada = uslugi_vat_spolki.rada_metody_jpk(cfg, conn, pierwszy=pierwszy_d, ostatni=ostatni_d)
                raise PodatkiError(
                    f"Kartoteka statusu VAT spółki nie rozstrzyga metody JPK za okres {okres_profilu} "
                    f"(miesięczna albo kwartalna, art. 99 ust. 2 i 3 ustawy o VAT). {rada}",
                    kod="ile_odlozyc.metoda_vat_nieustalona",
                )
            if kwartalna_z_profilu is None:
                raise PodatkiError(
                    f"Brak profilu podatkowego obejmującego okres {okres_profilu} — program nie może "
                    "rozstrzygnąć, czy VAT jest miesięczny, czy kwartalny (art. 99 ust. 2 i 3 "
                    "ustawy o VAT). Uzupełnij profil w kartotece („Profile podatkowe”).",
                    kod="ile_odlozyc.metoda_vat_nieustalona",
                )
            kwartalna = kwartalna_z_profilu
        kwota, powod = _vat_miesiaca(cfg, conn, okres, kwartalna=kwartalna, po_koncu=koniec is not None)
        if kwota is None:
            return Skladnik.nieznana(powod)
        suma += kwota
    return Skladnik.kwota_z(suma)


def _okres_obrotowy_miesiaca(
    conn: sqlite3.Connection, okres: str
) -> ksiegi_model.OkresObrotowy | None:
    """Okres obrotowy miesiąca — ta sama reguła co w
    `uslugi.rozliczenie` (pytany najpierw OSTATNI dzień miesiąca,
    bo pierwszy okres spółki wolno połączyć z rokiem następnym)."""
    znaleziony = ksiegi_model.okres_dla_daty(conn, _ostatni_dzien(okres))
    if znaleziony is not None:
        return znaleziony
    return ksiegi_model.okres_dla_daty(conn, _pierwszy_dzien(okres))


def _cit_wiersz(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, do_m: int
) -> tuple[Skladnik, Decimal, Decimal | None]:
    """Należne CIT na dziś, zaliczki CIT zapłacone w tym samym okresie i różnica
    pod progiem art. 25 ust. 18 (`None`, gdy nie dotyczy).

    Zwolnienie z zaliczek na starcie daje „nie dotyczy” z powodem: zaliczka wynosi
    zero, więc podatek narastająco nie jest zaliczką do wpłaty. Różnica, którą
    program nie każe wpłacić (`Zaliczka.do_zaplaty` zero przy dodatniej różnicy),
    wraca jako trzecia wartość, żeby wiersz pokazał zero do wpłaty, a nie całą różnicę.

    Należne: podatek narastająco do OSTATNIEGO miesiąca zaliczkowego
    kartoteki CIT w zasięgu (`podatek_narastajaco` z tej samej funkcji co
    zakładka CIT), przed odjęciem zaliczek. Zapłacone: `zaplacono` tej samej
    zaliczki, czyli wpłaty ZA miesiące tego okresu obrotowego do tego
    miesiąca. Okres obrotowy może być dłuższy niż rok kalendarzowy i zacząć
    się w innym miesiącu, więc wpłaty nie mogą być filtrowane po roku ekranu.
    Kwartalnik nie ma czego płacić, dopóki nie minie kwartał, więc brak
    miesiąca zaliczkowego to prawdziwe zero, nie „nieznana”."""
    ostatni_miesiac = f"{rok}-{do_m:02d}"
    okres_obrotowy = _okres_obrotowy_miesiaca(conn, ostatni_miesiac)
    if okres_obrotowy is None:
        return (
            Skladnik.nieznana(
                f"Miesiąc {ostatni_miesiac} nie należy do żadnego okresu "
                "obrotowego (`ksiegi okres otworz`) — nie ma okresu, w którym "
                "liczyłaby się zaliczka CIT."
            ),
            Decimal("0"),
            None,
        )
    try:
        miesiace = uslugi_cit.miesiace_zaliczek(cfg, conn, okres_id=okres_obrotowy.id)
        zaliczka_months = [m for m in miesiace if m <= ostatni_miesiac]
        if not zaliczka_months:
            return Skladnik.kwota_z(Decimal("0")), Decimal("0"), None
        zaliczka = uslugi_cit.zaliczka(
            cfg, conn, okres_id=okres_obrotowy.id, miesiac=zaliczka_months[-1]
        )
        if zaliczka.zwolniona_z_zaliczek:
            return (
                Skladnik.nie_dotyczy(
                    "zwolnienie z zaliczek na starcie (art. 25 ust. 11–16 ustawy o CIT)"
                ),
                zaliczka.zaplacono,
                None,
            )
        # Należne PRZED odjęciem zaliczek zapłaconych: je odejmuje `_roznica`
        # od wpłat. `zaplacono` idzie z tej samej funkcji, więc okres wpłat
        # zgadza się z okresem należnych.
        roznica = zaliczka.podatek_narastajaco - zaliczka.zaplacono
        pod_progiem = roznica if roznica > 0 and zaliczka.do_zaplaty == 0 else None
        return Skladnik.kwota_z(zaliczka.podatek_narastajaco), zaliczka.zaplacono, pod_progiem
    except (PodatkiError, NieprawidloweDaneError, KsiegiError) as blad:
        if blad.kod not in _KODY_NIEZNANEJ_CIT:
            raise
        return Skladnik.nieznana(str(blad)), Decimal("0"), None


def zestawienie_roczne(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    dzisiaj: date | None = None,
) -> DaneZestawieniaRocznego:
    """„Należne a wpłacone na dziś” za rok `rok` — VAT, PIT (zaliczki),
    składka zdrowotna i CIT (spółka). Czysty odczyt, bez sieci.

    Należne są sumą za miesiące DO bieżącego miesiąca (rok bieżący) albo
    za cały rok (lata zamknięte); miesiące przyszłe nie są wliczane i
    `uwagi` mówi do kiedy liczone. Po `data_zakonczenia` składka i zaliczki PIT nie są należne, poza zaliczką
    za kwartał zakończenia przy wpłatach kwartalnych; VAT liczy się z rejestrów dalej, a CIT spółki jak dotąd.
    Na ryczałcie wiersz PIT to zaliczki ryczałtu (PIT-28). Wpłacone zawsze czytane z ewidencji
    wpłat ZA miesiące roku (`podatki.wplaty`), niezależnie od daty
    przelewu. CIT spółki liczy się za jej rok obrotowy (okres, w którym leży
    ostatni miesiąc zestawienia), a uwagi podają jego daty. Formy prawne rozstrzyga
    `uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe` — jeden predykat,
    nie `cfg.rodzaj_ksiegi` (reguła twarda 6)."""
    dzis = dzisiaj if dzisiaj is not None else date.today()
    prowadzi_ksiegi = ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    sp_cywilna = uslugi_spolka.jest_spolka_cywilna(cfg)
    if rok > dzis.year:
        # Rok, który jeszcze nie trwa, nie ma „należnych na dziś”:
        # każda liczba byłaby prognozą, a ten ekran prognoz nie obiecuje.
        nieznany_rok = Skladnik.nieznana(
            f"Rok {rok} jeszcze nie trwa — kwoty na dziś nie istnieją."
        )
        wiersze = tuple(
            WierszZestawienia(nazwa, nieznany_rok, Decimal("0"), "—", None)
            for nazwa in ("VAT", "PIT — zaliczki", "Składka zdrowotna", "CIT — zaliczki")
        )
        return DaneZestawieniaRocznego(
            rok=rok,
            do_miesiaca="",
            wiersze=wiersze,
            uwagi=(nieznany_rok.powod,),
        )
    do_m = dzis.month if rok == dzis.year else 12
    do_miesiaca = f"{rok}-{do_m:02d}"

    # Brak stawki limitu albo przekroczenie bez pewnego wyniku: należny VAT
    # nie jest znany, więc wiersz jest „nieznany” z powodem, a nie zerem.
    try:
        vat_nalezne = _vat_nalezny(cfg, conn, rok, do_m)
    except PodatkiError as blad:
        vat_nalezne = Skladnik.nieznana(str(blad))
    except NieprawidloweDaneError as blad:
        if blad.kod not in _KODY_NIEZNANEJ_VAT:
            raise
        vat_nalezne = Skladnik.nieznana(str(blad))
    # VAT-9M importu usług podatnika nieczynnego nie ma wiersza rejestru, więc jego należny VAT dolicza się tutaj.
    vat_9m = uslugi_zakupy_zagraniczne.vat_9m_roku(conn, rok, do_m)
    vat_nalezne = _zsumuj((vat_nalezne, Skladnik.kwota_z(sum((kwota for _, kwota, _ in vat_9m), Decimal("0")))))
    vat_wplacone = wplaty.suma_zaplacona_za_okresy_do(
        conn, rodzaj=wplaty.RODZAJ_VAT, rok=rok, do_miesiaca=f"{rok}-12"
    )

    # PIT i zdrowotna: suma należnych per miesiąc; odmowa dowolnego
    # miesiąca czyni CAŁY wiersz „nieznaną” — suma z nieznanym
    # składnikiem nie jest sumą. Zaliczka każdego miesiąca idzie raz do
    # słownika i z niego biorą oba wiersze.
    def _suma_pit_i_zdrowotnej(
        zaliczki: dict[str, tuple[Decimal, Decimal] | _NieznanaMiesiaca],
        kwota_miesiaca: Callable[[str, tuple[Decimal, Decimal] | _NieznanaMiesiaca], Decimal],
    ) -> Skladnik:
        suma = Decimal("0")
        for okres, wynik in zaliczki.items():
            try:
                suma += kwota_miesiaca(okres, wynik)
            except _NieznanaMiesiaca as blad:
                return Skladnik.nieznana(
                    f"{blad} (przy liczeniu miesiąca {okres})"
                )
        return Skladnik.kwota_z(suma)

    rodzaj_pit = wplaty.RODZAJ_ZALICZKA_PIT
    if sp_cywilna:
        pit_nalezne = Skladnik.nie_dotyczy(_POWOD_PIT_WSPOLNIKOW)
        zdrowotna_nalezne = Skladnik.nie_dotyczy(_POWOD_PIT_WSPOLNIKOW)
    elif prowadzi_ksiegi:
        powod_fizyczna = (
            "spółka nie płaci zaliczek PIT ani składki zdrowotnej "
            "przedsiębiorcy"
        )
        pit_nalezne = Skladnik.nie_dotyczy(powod_fizyczna)
        zdrowotna_nalezne = Skladnik.nie_dotyczy(powod_fizyczna)
    else:
        ryczalt = _ryczalt_nalezny(cfg, conn, rok, do_m)
        if ryczalt is None:
            zaliczki = {
                okres: _zaliczka_miesiaca_albo_odmowa(cfg, conn, okres)
                for okres in _miesiace_zakresu(cfg, conn, rok, do_m)
            }
            pit_nalezne = _suma_pit_i_zdrowotnej(zaliczki, lambda _okres, wynik: _pit_miesiaca(wynik))
            zdrowotna_nalezne = _suma_pit_i_zdrowotnej(
                zaliczki, lambda okres, wynik: _skladka_miesiaca(cfg, conn, okres, wynik)
            )
        else:
            # Ryczałt: PIT z `_ryczalt_nalezny`, składka z tej samej funkcji co Płatności; silnik zaliczki PIT nie idzie.
            pit_nalezne, rodzaj_pit = ryczalt, wplaty.RODZAJ_ZALICZKA_RYCZALTU
            zdrowotna_nalezne = _skladka_ryczaltu_zestawienia(cfg, conn, rok, do_m)
    pit_wplacone = wplaty.suma_zaplacona_za_okresy_do(
        conn, rodzaj=rodzaj_pit, rok=rok, do_miesiaca=f"{rok}-12"
    )
    zdrowotna_wplacone = wplaty.suma_zaplacona_za_okresy_do(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        rok=rok,
        do_miesiaca=f"{rok}-12",
    )

    cit_pod_progiem: Decimal | None = None
    if prowadzi_ksiegi:
        cit_nalezne, cit_wplacone, cit_pod_progiem = _cit_wiersz(cfg, conn, rok, do_m)
    else:
        cit_nalezne = Skladnik.nie_dotyczy(
            "zaliczki CIT płaci spółka, nie działalność jednoosobowa"
        )
        cit_wplacone = wplaty.suma_zaplacona_za_okresy_do(
            conn, rodzaj=wplaty.RODZAJ_ZALICZKA_CIT, rok=rok, do_miesiaca=f"{rok}-12"
        )

    wiersze_zestawienia: list[WierszZestawienia] = []
    for nazwa, nalezne, wplacone in (
        ("VAT", vat_nalezne, vat_wplacone),
        ("PIT — zaliczki", pit_nalezne, pit_wplacone),
        ("Składka zdrowotna", zdrowotna_nalezne, zdrowotna_wplacone),
        ("CIT — zaliczki", cit_nalezne, cit_wplacone),
    ):
        roznica_tekst, roznica = _roznica(nalezne, wplacone)
        if nazwa == "CIT — zaliczki" and cit_pod_progiem is not None:
            roznica_tekst = (
                f"nie wpłaca się: różnica {formatuj_kwote(cit_pod_progiem)} zł "
                "mieści się w progu art. 25 ust. 18"
            )
            roznica = Decimal("0")
        wiersze_zestawienia.append(
            WierszZestawienia(
                nazwa=nazwa,
                nalezne=nalezne,
                wplacone=wplacone,
                roznica_tekst=roznica_tekst,
                roznica=roznica,
            )
        )

    uwagi = [
        "Należne liczone za miesiące od rozpoczęcia działalności do "
        f"{do_miesiaca}; miesiące późniejsze nie są jeszcze należne.",
        "Wpłacone to suma z ewidencji wpłat ZA miesiące tego roku, "
        "bez odczytu mikrorachunku.",
    ]
    for okres_9m, kwota_9m, termin_9m in vat_9m:
        uwagi.append(
            f"VAT-9M: import usług podatnika nieczynnego za {okres_9m} to {formatuj_kwote(kwota_9m)} zł VAT należnego, "
            f"do wykazania w deklaracji VAT-9M do {termin_9m.isoformat()} (art. 99 ust. 9 ustawy o VAT). "
            "Wliczony do należnego VAT, bo nie ma go w JPK_V7M."
        )
    try:
        koniec = zakonczenie_przed_okresem(cfg, conn, do_miesiaca)
    except KpirError:
        # Rozjazd daty końca jest już powodem w wierszach PIT i składki.
        koniec = None
    if koniec is not None:
        uwagi.append(
            f"Działalność zakończyła się {koniec:%d.%m.%Y}: składka zdrowotna i zaliczki PIT kończą się na miesiącu "
            "zakończenia. Przy wpłatach kwartalnych zaliczka PIT albo ryczałtu za kwartał zakończenia jest należna "
            "w jego 3. miesiącu, a VAT liczy się z rejestrów także po zakończeniu."
        )
    if prowadzi_ksiegi:
        # Ten sam okres, z którego `_cit_wiersz` bierze należne i zaliczki: rok
        # obrotowy spółki, nie kalendarzowy. Bez tej uwagi wiersz CIT czytałby się
        # jak suma roku kalendarzowego, a tak nie jest.
        okres_obrotowy = _okres_obrotowy_miesiaca(conn, do_miesiaca)
        if okres_obrotowy is not None:
            uwagi.append(
                "Wyjątek dla CIT spółki: zaliczki liczą się za rok obrotowy "
                f"{okres_obrotowy.data_od:%d.%m.%Y}–{okres_obrotowy.data_do:%d.%m.%Y} "
                f"(wpłaty ZA miesiące od początku tego okresu do {do_miesiaca}). "
                "Wpłaty za miesiące spoza okresu, także z tego samego roku "
                "kalendarzowego, się nie wliczają."
            )
    if cit_pod_progiem is not None:
        uwagi.append(
            "CIT: różnica narastająco mieści się w progu z art. 25 ust. 18 ustawy o CIT, "
            "więc zaliczki nie wpłaca się. Kwota nie znika: wraca razem z kolejną zaliczką, "
            "a po przekroczeniu progu wpłaca się całość różnicy."
        )
    if rok == dzis.year:
        uwagi.append(
            "Miesiąc bieżący jest niezamknięty — jego kwoty są szacunkiem "
            "na dziś i zmienią się do zamknięcia."
        )
    return DaneZestawieniaRocznego(
        rok=rok,
        do_miesiaca=do_miesiaca,
        wiersze=tuple(wiersze_zestawienia),
        uwagi=tuple(uwagi),
    )

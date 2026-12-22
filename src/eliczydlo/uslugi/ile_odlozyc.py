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
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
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
_KODY_NIEZNANEJ: frozenset[str] = frozenset(
    {
        "podatki.brak_stawek_dla_roku",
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


def _wiersz_bez_faktury(w: sqlite3.Row) -> WierszWplatyKlienta:
    """Wpłata bez dopasowanej faktury: VAT nie wiadomo, bo nie wiadomo, z czego."""
    return WierszWplatyKlienta(
        pozycja_id=int(w["id"]),
        data=str(w["data_waluty"]),
        kwota_tekst=f"{formatuj_kwote(Decimal(str(w['kwota'])))} zł",
        faktura="",
        vat_tekst="—",
        vat=None,
        powod_vat=_POWOD_BEZ_FAKTURY,
    )


def _wiersz_faktury(wplaty: list[sqlite3.Row]) -> WierszWplatyKlienta:
    """Faktura z jej wpłatami miesiąca. Kwota to SUMA wpłat za nią, a VAT
    faktury jest pewny tylko wtedy, gdy ta suma równa się brutto faktury.
    Wpłata częściowa albo nadpłata to „nieznana” z powodem: VAT proporcjonalny
    do wpłaty byłby drugim silnikiem podatkowym."""
    pierwsza = wplaty[0]
    suma = sum((Decimal(str(w["kwota"])) for w in wplaty), Decimal("0"))
    numer = str(pierwsza["numer"]) if pierwsza["numer"] else ""
    vat: Decimal | None
    powod = ""
    if pierwsza["waluta"] not in (None, "", "PLN"):
        # Kwota VAT jest w walucie faktury, a wpłata z wyciągu w złotych: ich
        # zrównanie liczbowe nic nie dowodzi, więc VAT nie jest pewny.
        vat = None
        powod = f"faktura {numer} jest w walucie {pierwsza['waluta']}, nie w złotych"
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
        kwota_tekst=f"{formatuj_kwote(suma)} zł",
        faktura=numer if liczba == 1 else f"{numer}, wpłat: {liczba}",
        vat_tekst=f"{formatuj_kwote(vat)} zł" if vat is not None else "—",
        vat=vat,
        powod_vat=powod,
    )


@dataclass(frozen=True)
class _Pominiete:
    """Wpływy wyciągu miesiąca, które NIE wchodzą do rezerwy, z powodu. Liczba
    i suma idą do uwagi, żeby właściciel widział kwotę wyłączoną z rezerwy."""

    oznaczone: int
    oznaczone_kwota: Decimal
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
               w.faktura_zakupu_id,
               f.numer, f.vat, f.brutto, f.waluta,
               EXISTS (SELECT 1 FROM wyciag_pozycja_bez_dopasowania AS b
                        WHERE b.pozycja_id = w.id) AS brak_dopasowania
          FROM wyciag_pozycja AS w
          LEFT JOIN faktura_sprzedazy AS f ON f.id = w.faktura_sprzedazy_id
         WHERE substr(w.data_waluty, 1, 7) = ?
         ORDER BY w.data_waluty, w.id
        """,
        (okres,),
    ).fetchall()
    # Filtr „wpływ” w PYTHONIE, nie w SQL: `kwota` to TEXT, a SQLite
    # porównuje napis z liczbą zawsze na korzyść napisu ("−500" > 0
    # wyszłoby prawdą). Dokładną decyzję bierze Decimal, jak w
    # `bank.dopasowanie.dopasuj_pozycje`.
    wiersze = [w for w in wiersze if Decimal(str(w["kwota"])) > 0]
    oznaczone = [w for w in wiersze if w["brak_dopasowania"]]
    # Wpływ dopasowany do faktury ZAKUPU (zwrot od dostawcy, korekta) nie jest
    # wpłatą klienta: nie ma faktury sprzedaży, więc bez tego filtru zgasiłby
    # „razem” z powodem „nie jest dopasowana do faktury sprzedaży”.
    zakupowe = [w for w in wiersze if w["faktura_zakupu_id"] is not None]
    wiersze = [
        w
        for w in wiersze
        if not w["brak_dopasowania"] and w["faktura_zakupu_id"] is None
    ]
    po_fakturze: dict[int, list[sqlite3.Row]] = {}
    for w in wiersze:
        if w["faktura_sprzedazy_id"] is not None:
            po_fakturze.setdefault(int(w["faktura_sprzedazy_id"]), []).append(w)

    gotowe: list[WierszWplatyKlienta] = []
    widziane: set[int] = set()
    for w in wiersze:
        if w["faktura_sprzedazy_id"] is None:
            gotowe.append(_wiersz_bez_faktury(w))
            continue
        faktura_id = int(w["faktura_sprzedazy_id"])
        if faktura_id not in widziane:
            widziane.add(faktura_id)
            gotowe.append(_wiersz_faktury(po_fakturze[faktura_id]))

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
            (Decimal(str(w["kwota"])) for w in oznaczone), Decimal("0")
        ),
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


def _pit_i_zdrowotna_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    prowadzi_ksiegi: bool,
) -> tuple[Skladnik, Skladnik]:
    """`(zaliczka PIT, składka zdrowotna)` za miesiąc — kwoty z tego
    samego źródła co zakładka Płatności (`dane_zaliczki`). Przed
    liczeniem sprawdzany jest profil: silnik ma zachowany fallback
    „brak profilu → liniowy”, ale rezerwa ma odpowiedzieć „nieznana”
    zamiast zgadywać stawkę podatnika."""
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
        )
    try:
        koniec_dzialalnosci = zakonczenie_przed_okresem(cfg, conn, okres)
    except KpirError as blad:
        return Skladnik.nieznana(str(blad)), Skladnik.nieznana(str(blad))
    if koniec_dzialalnosci is not None:
        if uslugi_podatki.pit_kwartal_po_zakonczeniu(cfg, conn, okres) is None:
            # Za miesiąc po końcu działalności PIT i składka to prawdziwe zero, nie brak wiedzy: nic nie należy.
            zdanie = tekst_po_zakonczeniu(koniec_dzialalnosci, okres)
            kwartalna = _zaliczka_ryczaltu_kwartalu(cfg, conn, okres)
            if kwartalna is None:
                return Skladnik.nie_dotyczy(zdanie), Skladnik.nie_dotyczy(zdanie)
            return kwartalna, Skladnik.nie_dotyczy(tekst_skladki_po_zakonczeniu(koniec_dzialalnosci, okres))
        # Miesiąc 3 kwartału niesie zaliczkę za kwartał, a składki za ten miesiąc nie ma.
        zdanie_skladki = tekst_skladki_po_zakonczeniu(koniec_dzialalnosci, okres)
        try:
            dane = uslugi_podatki.dane_zaliczki(
                cfg, conn, koniec_dzialalnosci.strftime("%Y-%m")
            ).wynik
        except (PodatkiError, NieprawidloweDaneError) as blad:
            if blad.kod not in _KODY_NIEZNANEJ:
                raise
            return Skladnik.nieznana(str(blad)), Skladnik.nie_dotyczy(zdanie_skladki)
        return (
            Skladnik.kwota_z(uslugi_podatki.zaliczka_kwartalu_po_zakonczeniu(dane)),
            Skladnik.nie_dotyczy(zdanie_skladki),
        )
    try:
        podatki_profil.obowiazujacy(
            conn, podatki_profil.dzien_profilu_w_okresie(okres, cfg.data_rozpoczecia)
        )
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        return Skladnik.nieznana(str(blad)), Skladnik.nieznana(str(blad))
    try:
        wynik = uslugi_podatki.dane_zaliczki(cfg, conn, okres).wynik
    except (PodatkiError, NieprawidloweDaneError) as blad:
        if blad.kod not in _KODY_NIEZNANEJ:
            raise
        return Skladnik.nieznana(str(blad)), Skladnik.nieznana(str(blad))
    return (
        Skladnik.kwota_z(wynik.zaliczka_biezaca),
        Skladnik.kwota_z(wynik.skladka_zdrowotna),
    )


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
    if not prowadzi_ksiegi:
        sprawdz_okres_w_zakresie_dzialalnosci(cfg, okres)

    wplaty_klientow, vat, pominiete = _wplaty_klientow(conn, okres)
    pit, zdrowotna = _pit_i_zdrowotna_miesiaca(
        cfg, conn, okres, prowadzi_ksiegi=prowadzi_ksiegi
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
    else:
        uwagi.append(
            "PIT i składka zdrowotna to kwoty ZA CAŁY miesiąc wyliczone "
            "przez program: przy kilku wpłatach w miesiącu nie sumuje "
            "się ich po wierszach."
        )
    bez_pewnego_vat = [w for w in wplaty_klientow if w.powod_vat]
    if bez_pewnego_vat:
        uwagi.append(
            f"Pozycje bez pewnej kwoty VAT: {len(bez_pewnego_vat)}. Pod tabelą "
            "jest powód pierwszej z nich. Wpłata częściowa albo nadpłata zostaje "
            "„nieznana”, aż faktura zostanie opłacona w całości w tym miesiącu; "
            "faktura w walucie obcej zostaje „nieznana” bez względu na wpłaty."
        )
    if pominiete.oznaczone:
        uwagi.append(
            f"Wpływy oznaczone w wyciągu jako „brak dopasowania” do faktury: "
            f"{pominiete.oznaczone} na kwotę "
            f"{formatuj_kwote(pominiete.oznaczone_kwota)} zł. Nie są wpłatami "
            "klientów i nie wchodzą do rezerwy."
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
        if blad.kod not in _KODY_NIEZNANEJ:
            raise
        raise _NieznanaMiesiaca(str(blad)) from blad
    if koniec_dzialalnosci is None:
        return wynik.zaliczka_biezaca, wynik.skladka_zdrowotna
    # Miesiąc 3 kwartału po końcu (`_miesiace_zakresu`): zaliczka za kwartał, bez składki za ten miesiąc.
    return uslugi_podatki.zaliczka_kwartalu_po_zakonczeniu(wynik), Decimal("0")


class _NieznanaMiesiaca(Exception):
    """Wewnętrzny sygnał odmowy dla jednego miesiąca zestawienia.
    Treść idzie 1:1 do `Skladnik.powod` wiersza."""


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


def _vat_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[Decimal | None, str]:
    """Należny VAT miesiąca `(kwota, "")` albo `(None, powód)`, gdy P_39 okresu jest nieznane. Podatnik kwartalny
    ma jedną należność za kwartał (art. 103 ust. 2 ustawy o VAT): P_51 deklaracji kwartalnej w ostatnim miesiącu
    kwartału, a w dwóch pierwszych zero."""
    if rv_nabycie.okres_kwartalny(conn, okres):
        if int(okres[5:7]) % 3:
            return Decimal("0"), ""
        kwartal = jpk_dane.zbierz_kwartal(
            conn, okres, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, okres)
        ).kwartal_dane
        return jpk_dane.odczyt_lub_powod(
            lambda: jpk_dane.nalezny_vat_po_obnizeniu(conn, okres, kwartal.p_51_do_zaplaty)
        )
    return jpk_dane.odczyt_lub_powod(
        lambda: jpk_dane.nalezny_vat_po_obnizeniu(
            conn,
            okres,
            jpk_dane.zbierz(
                conn, okres, cfg=cfg, korekty=uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, okres)
            ).p_51_do_zaplaty,
        )
    )


def _vat_nalezny(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, do_m: int) -> Skladnik:
    """Suma P_51 miesięcy styczeń..`do_m` — ta sama wielkość, którą
    pokazuje zakładka Płatności i krok 4/6. Puste rejestry miesiąca to
    prawdziwe zero należnego. Miesiąc z nieznanym P_39 czyni całą sumę nieznaną z jego powodem:
    suma z nieznanym składnikiem nie jest sumą."""
    suma = Decimal("0")
    for m in range(1, do_m + 1):
        kwota, powod = _vat_miesiaca(cfg, conn, f"{rok}-{m:02d}")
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
) -> tuple[Skladnik, Decimal]:
    """Należne CIT na dziś i zaliczki CIT zapłacone w tym samym okresie.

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
        )
    try:
        miesiace = uslugi_cit.miesiace_zaliczek(cfg, conn, okres_id=okres_obrotowy.id)
        zaliczka_months = [m for m in miesiace if m <= ostatni_miesiac]
        if not zaliczka_months:
            return Skladnik.kwota_z(Decimal("0")), Decimal("0")
        zaliczka = uslugi_cit.zaliczka(
            cfg, conn, okres_id=okres_obrotowy.id, miesiac=zaliczka_months[-1]
        )
        # Należne PRZED odjęciem zaliczek zapłaconych: je odejmuje `_roznica`
        # od wpłat. `zaplacono` idzie z tej samej funkcji, więc okres wpłat
        # zgadza się z okresem należnych.
        return Skladnik.kwota_z(zaliczka.podatek_narastajaco), zaliczka.zaplacono
    except (PodatkiError, NieprawidloweDaneError, KsiegiError) as blad:
        if blad.kod not in _KODY_NIEZNANEJ_CIT:
            raise
        return Skladnik.nieznana(str(blad)), Decimal("0")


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
    `uwagi` mówi do kiedy liczone. Wpłacone zawsze czytane z ewidencji
    wpłat ZA miesiące roku (`podatki.wplaty`), niezależnie od daty
    przelewu. CIT spółki liczy się za jej rok obrotowy (okres, w którym leży
    ostatni miesiąc zestawienia), a uwagi podają jego daty. Formy prawne rozstrzyga
    `uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe` — jeden predykat,
    nie `cfg.rodzaj_ksiegi` (reguła twarda 6)."""
    dzis = dzisiaj if dzisiaj is not None else date.today()
    prowadzi_ksiegi = ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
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
    vat_wplacone = wplaty.suma_zaplacona_za_okresy_do(
        conn, rodzaj=wplaty.RODZAJ_VAT, rok=rok, do_miesiaca=f"{rok}-12"
    )

    # PIT i zdrowotna: suma należnych per miesiąc; odmowa dowolnego
    # miesiąca czyni CAŁY wiersz „nieznaną” — suma z nieznanym
    # składnikiem nie jest sumą.
    def _suma_pit_i_zdrowotnej(
        wybierz: Callable[[tuple[Decimal, Decimal]], Decimal],
    ) -> Skladnik:
        suma = Decimal("0")
        for okres in _miesiace_zakresu(cfg, conn, rok, do_m):
            try:
                suma += wybierz(_zaliczka_miesiaca(cfg, conn, okres))
            except _NieznanaMiesiaca as blad:
                return Skladnik.nieznana(
                    f"{blad} (przy liczeniu miesiąca {okres})"
                )
        return Skladnik.kwota_z(suma)

    if prowadzi_ksiegi:
        powod_fizyczna = (
            "spółka nie płaci zaliczek PIT ani składki zdrowotnej "
            "przedsiębiorcy"
        )
        pit_nalezne = Skladnik.nie_dotyczy(powod_fizyczna)
        zdrowotna_nalezne = Skladnik.nie_dotyczy(powod_fizyczna)
    else:
        pit_nalezne = _suma_pit_i_zdrowotnej(lambda p: p[0])
        zdrowotna_nalezne = _suma_pit_i_zdrowotnej(lambda p: p[1])
    pit_wplacone = wplaty.suma_zaplacona_za_okresy_do(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, rok=rok, do_miesiaca=f"{rok}-12"
    )
    zdrowotna_wplacone = wplaty.suma_zaplacona_za_okresy_do(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        rok=rok,
        do_miesiaca=f"{rok}-12",
    )

    if prowadzi_ksiegi:
        cit_nalezne, cit_wplacone = _cit_wiersz(cfg, conn, rok, do_m)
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
        "Wpłacone to suma z ewidencji wpłat ZA miesiące tego roku "
        "(`podatki wplata`), bez odczytu mikrorachunku.",
    ]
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

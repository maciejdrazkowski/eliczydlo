"""Model danych faktury sprzedaży: pozycje, nagłówek, sumy per stawka
VAT. Struktura odpowiada wprost polom FA(3) potrzebnym w `faktury/fa3.py`
.

Status VAT sprzedawcy jest PARAMETREM (`tryb_vat`), nie stałą wpisaną w
kod: podatnik niezarejestrowany jako VAT czynny (status z białej listy:
`statusVat: "Niezarejestrowany"`) ma tryb `zwolniony_113`. Po VAT-R
przełącznik to `tryb_vat="vat"`, bez zmiany kodu.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, get_args

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.oss.model import OssPozycja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.momenty import data_obowiazku_vat, data_przychodu_pit, termin_wystawienia_faktury
from eliczydlo.terminarz.swieta import ostatni_dzien_roboczy_przed

TrybVAT = Literal["vat", "zwolniony_113"]

#: Rodzaj identyfikatora nabywcy w `Podmiot2/DaneIdentyfikacyjne` FA(3):
#: `nip` (krajowy NIP), `vat_ue` (`KodUE` + `NrVatUE`, nabywca z UE),
#: `nr_id` (`KodKraju` + `NrID`, nabywca spoza UE albo bez numeru VAT UE),
#: `brak_id` (`BrakID`, nabywca bez identyfikatora, krajowy albo spoza UE, np. osoba fizyczna nieprowadząca działalności).
RodzajIdentyfikatora = Literal["nip", "vat_ue", "nr_id", "brak_id"]
RODZAJE_IDENTYFIKATORA: tuple[str, ...] = ("nip", "vat_ue", "nr_id", "brak_id")

#: Państwa członkowskie UE (kod ISO 3166-1 alfa-2, w tym PL). Greckim prefiksem
#: VAT UE jest "EL", a nie kod ISO "GR" — mapowanie w `prefiks_vat_ue`.
KRAJE_UE: frozenset[str] = frozenset(
    {
        "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR",
        "HU", "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK",
    }
)
_PREFIKS_VAT_UE_INNE_NIZ_ISO: dict[str, str] = {"GR": "EL"}


def prefiks_vat_ue(kod_kraju: str) -> str:
    """Prefiks numeru VAT UE (`KodUE`) dla kodu kraju ISO."""
    return _PREFIKS_VAT_UE_INNE_NIZ_ISO.get(kod_kraju, kod_kraju)

#: `Fa/TypKorekty` FA(3) (`TTypKorekty` w schemie): 1 — korekta skutkująca
#: w dacie ujęcia faktury pierwotnej, 2 — w dacie wystawienia faktury
#: korygującej, 3 — w dacie innej.
TypKorekty = Literal[1, 2, 3]
TYPY_KOREKTY: tuple[int, ...] = (1, 2, 3)
#: Rodzaj korygowanej faktury: `VAT` (FV, RodzajFaktury=KOR), `ZAL` (faktura zaliczkowa,
#: KOR_ZAL) albo `ROZ` (faktura rozliczeniowa, KOR_ROZ).
RodzajKorygowanej = Literal["VAT", "ZAL", "ROZ"]

#: Kody stawek dopuszczone w tym generatorze — podzbiór pełnego
#: wyliczenia `TStawkaPodatku` ze schemy FA(3). Kod to wprost wartość P_12
#: (poza "0", które w XML idzie jako "0 KR"). Marża i odwrotne obciążenie
#: pozostają poza zakresem.
#: `STAWKI_ZAGRANICZNE` (0 WDT, 0 EX, np I, np II) nie mają podatku w PLN,
#: więc są jedynymi dopuszczonymi w fakturze w walucie obcej (poza zwolnieniem SME, które ma `zw`).
STAWKI_ZAGRANICZNE: tuple[str, ...] = ("0 WDT", "0 EX", "np I", "np II")
STAWKI_DOPUSZCZONE = ("23", "8", "5", "0", "zw", *STAWKI_ZAGRANICZNE)
#: Stawki, które niesie raport kasy RO (`rejestr_vat.raport_kasy`): 23, 8 i 5 % (K_15 do K_20), 0 % (K_13) i zw (K_10).
#: Faktura do paragonu w trybie `vat` z inną stawką nie ma w raporcie swojej sprzedaży, a jej wiersz nie wchodzi do sum
#: deklaracji, więc kwota by zginęła.
STAWKI_RAPORTU_KASY: tuple[str, ...] = ("23", "8", "5", "0", "zw")

#: Stawki, których procent czyta się z rejestru reguł na dzień (art. 146ef ust. 1
#: ustawy o VAT): kod stawki -> klucz rejestru. Stawki bez klucza nie mają wartości
#: w rejestrze, więc ich procent nie jest czytany z niego.
KLUCZE_STAWEK_VAT: dict[str, str] = {
    "23": rejestr_regul.VAT_STAWKA_PODSTAWOWA,
    "8": rejestr_regul.VAT_STAWKA_OBNIZONA_8,
    "5": rejestr_regul.VAT_STAWKA_OBNIZONA_5,
}


def metoda_kasowa_dotyczy(stawki: Iterable[str]) -> bool:
    """Czy faktura o tych stawkach może iść na metodzie kasowej (art. 21 ust. 1 ustawy o VAT).

    WDT jest poza metodą kasową (art. 21 ust. 6 pkt 2 lit. b, który wyłącza art. 20 ust. 1-4): faktura idzie
    zwykłą drogą, bez P_16 i bez kasowego wiersza w rejestrze. Wystawienie i rejestr VAT pytają tę samą funkcję,
    więc odmowa przed numerem i wpis w rejestrze nie mogą się rozjechać."""
    return not any(stawka == "0 WDT" for stawka in stawki)


def nabywca_sprawdzany_w_wykazie(rodzaj_id: str) -> bool:
    """Czy stan nabywcy na metodzie kasowej bierze się z wykazu podatników VAT (art. 21 ust. 1 pkt 1 ustawy o VAT).

    Wykaz zna tylko polskie NIP. Nabywca z numerem VAT UE, nr_id albo bez identyfikatora nie ma w nim wpisu,
    więc stosuje się pkt 2 (180 dni od wykonania), a program nie zgaduje jego statusu."""
    return rodzaj_id == "nip"


def etykieta_stawki_raportu_kasy(stawka: str, na_dzien: date) -> str:
    """Napis stawki raportu kasy do przełącznika: 23, 8 i 5 % z rejestru na dzień, 0 %, a zwolniona bez znaku %."""
    if stawka == "zw":
        return "zw"
    if stawka == "0":
        return "0%"
    return f"{rejestr_regul.procent_tekst(KLUCZE_STAWEK_VAT[stawka], na_dzien)}%"


def procent_stawki(stawka: str, na_dzien: date) -> Decimal:
    """Ułamek podatku dla kodu stawki na dzień (P_6 faktury, dzień otrzymania zaliczki).

    23, 8 i 5 czyta z rejestru: brak reguły na ten dzień to `PodatkiError` (odmowa przed
    rezerwacją numeru), nigdy stała wartość. 0, zw i stawki zagraniczne nie mają podatku."""
    klucz = KLUCZE_STAWEK_VAT.get(stawka)
    if klucz is not None:
        return rejestr_regul.wartosc(klucz, na_dzien)
    return Decimal("0")

#: Podstawy zwolnienia w `P_19A` (art. 106e ust. 1 pkt 19 lit. a). Ust. 9 dotyczy roku rozpoczęcia.
PODSTAWA_ZWOLNIENIA_UST_1 = "art. 113 ust. 1 ustawy o podatku od towarów i usług"
PODSTAWA_ZWOLNIENIA_UST_9 = "art. 113 ust. 9 ustawy o podatku od towarów i usług"
#: Podstawa zwolnienia w państwie nabywcy w procedurze SME (art. 113b ust. 1 polskiej ustawy).
PODSTAWA_ZWOLNIENIA_SME = "art. 113b ust. 1 ustawy o podatku od towarów i usług"

#: Klucze i teksty `DodatkowyOpis` dla pośrednika w procedurze trójstronnej (art. 136 ust. 1).
KLUCZ_ADNOTACJA_POSREDNIKA = "adnotacja art. 136 ust. 1 pkt 1"
TEKST_ADNOTACJI_POSREDNIKA = "VAT: Faktura WE uproszczona na mocy art. 135–138 ustawy o ptu"
KLUCZ_STWIERDZENIE_POSREDNIKA = "stwierdzenie art. 136 ust. 1 pkt 2"
TEKST_STWIERDZENIA_POSREDNIKA = (
    "podatek z tytułu dokonanej dostawy zostanie rozliczony przez ostatniego w kolejności "
    "podatnika podatku od wartości dodanej"
)
KLUCZ_NR_VAT_UE_OSTATNIEGO = "numer VAT UE ostatniego w kolejności art. 136 ust. 1 pkt 4"

_GROSZ = Decimal("0.01")

#: Mapowanie kodu stawki -> (nr grupy P_13_x/P_14_x nagłówka, czy grupa ma P_14).
#: "0" mapuje na P_13_6_1 (0% krajowe, bez WDT/eksportu — jedyny
#: realistyczny wariant dla sprzedaży krajowej).
#: KOLEJNOŚĆ KLUCZY = kolejność grup w `xsd:sequence` elementu `Fa` schemy
#: `schemat_FA(3)_v1-0E.xsd` (P_13_1, P_13_2, P_13_3, P_13_6_1, P_13_7) —
#: `faktury.fa3.buduj_fa3` emituje grupy w tej kolejności; pilnuje jej
#: `tests/test_faktury_fa3.py`.
_GRUPA_STAWKI: dict[str, tuple[str, bool]] = {
    "23": ("1", True),
    "8": ("2", True),
    "5": ("3", True),
    "0": ("6_1", False),
    "0 WDT": ("6_2", False),
    "0 EX": ("6_3", False),
    "zw": ("7", False),
    "np I": ("8", False),
    "np II": ("9", False),
}


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def przelicz_na_pln(kwota: Decimal, kurs: Decimal) -> Decimal:
    """Kwota w walucie faktury przeliczona na złote po kursie NBP, z
    zaokrągleniem do grosza. Jedyne miejsce tego przelicznika: faktura
    (`netto_pln`), rejestr VAT i KPiR liczą z niego, więc nie rozjadą się."""
    return _zaokr(kwota * kurs)


@dataclass(frozen=True)
class PozycjaFaktury:
    nazwa: str
    ilosc: Decimal
    jm: str
    cena_netto: Decimal
    stawka_vat: str  # jedna z STAWKI_DOPUSZCZONE
    #: Czy towar/usługa tej pozycji należy do załącznika nr 15 do ustawy
    #: o VAT. To jest DECYZJA PODATNIKA, nie coś wyliczane
    #: automatycznie po PKWiU/nazwie — program tylko ją zapamiętuje i
    #: egzekwuje konsekwencje (próg MPP z rejestru reguł).
    zalacznik_15: bool = False
    #: `FaWiersz/StanPrzed` FA(3) — wiersz pokazuje stan PRZED korektą
    #: (faktura korygująca metodą „przed i po", patrz `faktury.fa3`).
    #: Taki wiersz wchodzi do sum ze znakiem minus: sumy faktury
    #: korygującej to różnice (P_13_x/P_14_x/P_15 — art. 106j ust. 2 pkt 5
    #: ustawy o VAT). Dozwolony wyłącznie w `DaneFaktury` z `korekta`.
    stan_przed: bool = False
    #: Oznaczenie w procedurze OSS (art. 130a-130d ustawy o VAT): rodzaj sprzedaży i stawka
    #: państwa konsumenta ze źródłem. `None` dla każdej pozycji poza OSS.
    oss: OssPozycja | None = None
    #: Rodzaj pozycji z załącznika nr 15: `True` towar, `False` usługa, `None` nie podano. Tylko dla
    #: pozycji z załącznikiem. Bramka JPK_V7K (art. 99 ust. 3a pkt 2 ustawy o VAT) liczy próg z
    #: samych towarów; `None` bramka traktuje zachowawczo, bo nie zgaduje rodzaju.
    towar_zal15: bool | None = None

    def __post_init__(self) -> None:
        if self.stawka_vat not in STAWKI_DOPUSZCZONE:
            raise ValueError(
                f"Nieobsługiwana stawka VAT {self.stawka_vat!r} — dopuszczone: "
                f"{STAWKI_DOPUSZCZONE}"
            )
        if self.ilosc <= 0:
            raise ValueError("Ilość pozycji musi być dodatnia.")
        if self.cena_netto < 0:
            raise ValueError("Cena netto nie może być ujemna.")
        if self.towar_zal15 is not None and not self.zalacznik_15:
            raise ValueError("Rodzaj towar/usługa podaje się tylko dla pozycji z załącznikiem nr 15.")

    @property
    def wartosc_netto(self) -> Decimal:
        return _zaokr(self.ilosc * self.cena_netto)

    def kwota_vat(self, na_dzien: date) -> Decimal:
        return _zaokr(self.wartosc_netto * procent_stawki(self.stawka_vat, na_dzien))

    @property
    def vat_panstwa(self) -> Decimal:
        """Podatek od wartości dodanej państwa konsumenta (OSS, IOSS). Nie jest polskim VAT, więc nie wchodzi do
        `kwota_vat`, rejestru ani JPK, ale nabywca go płaci: należy do ceny i do kwoty należności."""
        if self.oss is None or self.oss.stawka_panstwa is None:
            return Decimal("0.00")
        return _zaokr(self.wartosc_netto * self.oss.stawka_panstwa / 100)

    def wartosc_brutto(self, na_dzien: date) -> Decimal:
        return self.wartosc_netto + self.kwota_vat(na_dzien) + self.vat_panstwa


def _czy_mpp_obowiazkowy(
    zalacznik_15: bool,
    brutto: Decimal,
    na_dzien: date,
    *,
    nabywca_podatnik: bool,
    kurs: Decimal | None = None,
) -> bool:
    """Jedyne miejsce liczące regułę obowiązkowego MPP (art. 106e ust. 1
    pkt 18a ustawy o VAT). P_18A dotyczy dostawy na rzecz podatnika, więc dla nabywcy bez
    identyfikatora (konsumenta, `brak_id`) wynik to zawsze „nie”: `nabywca_podatnik=False`.
    `zalacznik_15` mówi, czy dokument obejmuje pozycję z załącznika nr 15, a `brutto` to kwota należności
    tego dokumentu (po korekcie, przy zaliczce jej kwota, przy rozliczeniu kwota pozostała do zapłaty).
    Próg z art. 108a ust. 1a ustawy o VAT czyta się z rejestru
    reguł na dzień P_6 — wszystkie sumy (`podsumuj_*`, `DaneFaktury._sumy`) wołają
    WYŁĄCZNIE tę funkcję („nie duplikuj reguły
    MPP"), żeby próg nie miał dwóch niezależnych implementacji. `kurs` przelicza brutto faktury w walucie
    obcej: próg 15 000 zł dotyczy też równowartości w walucie, liczonej jak podstawa opodatkowania."""
    prog = rejestr_regul.wartosc(rejestr_regul.VAT_PROG_MPP_BRUTTO, na_dzien)
    brutto_pln = brutto if kurs is None else przelicz_na_pln(brutto, kurs)
    return nabywca_podatnik and zalacznik_15 and brutto_pln > prog


def _opis_mpp(obowiazkowy: bool) -> str:
    """Tekst P_18A dla okna potwierdzenia i PDF (ten sam dla wszystkich rodzajów faktur)."""
    return (
        "obowiązkowy mechanizm podzielonej płatności (MPP)"
        if obowiazkowy
        else "mechanizm podzielonej płatności nieobowiązkowy"
    )


@dataclass(frozen=True)
class Sumy:
    """Podsumowanie pozycji faktury per stawka VAT oraz łącznie, szew „przygotuj / wyślij". Dialog potwierdzenia
    w GUI ma się karmić WYŁĄCZNIE tą strukturą przed
    wywołaniem `faktury.wystaw`, nigdy nie licząc sum samodzielnie
    ani nie konstruując
    fikcyjnego numeru faktury — numer nadaje dopiero `wystaw`."""

    #: stawka -> (suma netto, suma VAT, suma brutto) tylko dla stawek
    #: faktycznie użytych.
    per_stawka: dict[str, tuple[Decimal, Decimal, Decimal]]
    netto: Decimal
    vat: Decimal
    brutto: Decimal
    # P_18A — wynik `_czy_mpp_obowiazkowy`.
    mpp_obowiazkowy: bool
    #: P_18A słownie — do pokazania wprost w oknie potwierdzenia, bez
    #: tłumaczenia bool -> tekst przez GUI.
    mpp_obowiazkowy_opis: str
    #: Podatek państwa konsumenta (OSS, IOSS), zawarty w `brutto`, a nie w `vat`.
    vat_panstwa: Decimal = Decimal("0.00")


def dodaj_roznice_sum(przed: Sumy, roznica: Sumy) -> Sumy:
    """Sumy faktury po korekcie, gdy sumy sprzed korekty są zapisane w XML (`regula_sum = 1`): kwoty sprzed plus
    różnica korekty per stawka. P_18A bierze się z korekty, bo liczy się od należności po korekcie."""
    per_stawka = dict(przed.per_stawka)
    for stawka, (netto, vat, brutto) in roznica.per_stawka.items():
        netto_przed, vat_przed, brutto_przed = per_stawka.get(stawka, (Decimal("0.00"),) * 3)
        per_stawka[stawka] = (netto_przed + netto, vat_przed + vat, brutto_przed + brutto)
    return Sumy(
        per_stawka=per_stawka,
        netto=przed.netto + roznica.netto,
        vat=przed.vat + roznica.vat,
        brutto=przed.brutto + roznica.brutto,
        mpp_obowiazkowy=roznica.mpp_obowiazkowy,
        mpp_obowiazkowy_opis=roznica.mpp_obowiazkowy_opis,
        vat_panstwa=przed.vat_panstwa + roznica.vat_panstwa,
    )


@dataclass(frozen=True)
class PodgladZaliczki:
    """Kwoty ZAL albo ROZ z usługi, które okno pokazuje przed wysyłką do KSeF. Sumy liczy
    `podsumuj_zaliczke` albo `podsumuj_rozliczenie`, a okno ich nie liczy. Typ niesie tylko
    kwoty i napis P_18A, bo okno potwierdzenia pokazuje wyłącznie to (słownik per stawka z `Sumy` mu nie jest potrzebny)."""

    netto: Decimal
    vat: Decimal
    brutto: Decimal
    mpp_obowiazkowy_opis: str
    #: Treść ostrzeżenia art. 9a dla nabywcy z listy pracodawców; `None`, gdy go nie ma. Okno pyta o zgodę przed zleceniem.
    ostrzezenie_9a: str | None


def podsumuj_pozycje(
    pozycje: tuple["PozycjaFaktury", ...],
    na_dzien: date,
    *,
    nabywca_podatnik: bool,
    kurs: Decimal | None = None,
) -> Sumy:
    """Sumuje pozycje faktury per stawka VAT oraz łącznie, wraz z P_18A
    słownie. Przyjmuje SAME pozycje (bez reszty nagłówka
    faktury), bo w kreatorze GUI wywoływana jest PRZED zarezerwowaniem
    numeru przez `faktury.wystaw` (patrz `faktury/wystaw.py`), więc
    pełny `DaneFaktury` jeszcze nie istnieje. `na_dzien` to P_6: od niego
    zależy procent stawki z rejestru. `kurs` (VAT) podaje się przy walucie obcej, tylko do progu MPP.
    `nabywca_podatnik` jest wymagany, nawet gdy wołający czyta tylko netto albo brutto: nie ma
    wartości domyślnej, żeby żaden wołający nie zgadywał P_18A."""
    if not pozycje:
        raise ValueError("Nie można podsumować pustej listy pozycji faktury.")

    # Wiersz „stan przed korektą" (`stan_przed`) liczy się ze znakiem
    # minus — sumy faktury korygującej są różnicami „po minus przed".
    # Faktura podstawowa takich wierszy nie ma, więc jej sumy są bez zmian.
    def _netto(p: PozycjaFaktury) -> Decimal:
        return -p.wartosc_netto if p.stan_przed else p.wartosc_netto

    def _vat(p: PozycjaFaktury) -> Decimal:
        return -p.kwota_vat(na_dzien) if p.stan_przed else p.kwota_vat(na_dzien)

    per_stawka: dict[str, tuple[Decimal, Decimal, Decimal]] = {}
    for stawka in {p.stawka_vat for p in pozycje}:
        pozycje_stawki = [p for p in pozycje if p.stawka_vat == stawka]
        suma_netto = sum((_netto(p) for p in pozycje_stawki), Decimal("0.00"))
        suma_vat = sum((_vat(p) for p in pozycje_stawki), Decimal("0.00"))
        panstwa = sum((p.vat_panstwa for p in pozycje_stawki), Decimal("0.00"))
        per_stawka[stawka] = (suma_netto, suma_vat, suma_netto + suma_vat + panstwa)

    netto = sum((_netto(p) for p in pozycje), Decimal("0.00"))
    vat = sum((_vat(p) for p in pozycje), Decimal("0.00"))
    # Korekty sprzedaży OSS program nie wystawia, więc wierszy „stan przed” z podatkiem państwa nie ma.
    vat_panstwa = sum((p.vat_panstwa for p in pozycje), Decimal("0.00"))
    brutto = netto + vat + vat_panstwa

    # MPP liczy się od kwoty należności PO korekcie, jak przy ZAL i ROZ, a nie od różnicy sum: wiersze
    # „stan przed” nie są należnością faktury. Dla faktury podstawowej to ta sama kwota co `brutto`.
    brutto_po = sum(
        (p.wartosc_brutto(na_dzien) for p in pozycje if not p.stan_przed), Decimal("0.00")
    )
    mpp_obowiazkowy = _czy_mpp_obowiazkowy(
        any(p.zalacznik_15 for p in pozycje), brutto_po, na_dzien, nabywca_podatnik=nabywca_podatnik, kurs=kurs
    )
    mpp_obowiazkowy_opis = _opis_mpp(mpp_obowiazkowy)

    return Sumy(
        per_stawka=per_stawka,
        netto=netto,
        vat=vat,
        brutto=brutto,
        mpp_obowiazkowy=mpp_obowiazkowy,
        mpp_obowiazkowy_opis=mpp_obowiazkowy_opis,
        vat_panstwa=vat_panstwa,
    )


def dzien_powstania_kursu_vat(
    data_sprzedazy: date,
    data_wystawienia: date,
    *,
    usluga_budowlana: bool,
    nabywca_rodzaj_id: str,
    wdt: bool = False,
    usluga_art19a_5pkt4: bool = False,
    termin_platnosci: date | None = None,
) -> date:
    """Dzień, przed którym liczy się kurs VAT (art. 31a ust. 1 i 2 ustawy o VAT):
    wcześniejszy z dnia powstania obowiązku podatkowego (`momenty.data_obowiazku_vat`)
    i dnia wystawienia faktury. Tabela kursu pochodzi z dnia roboczego PRZED tym
    dniem (`dzien_kursu_vat`). To ten dzień przekazuje się do `kursy.nbp.pobierz`,
    który sam cofa się o dzień roboczy.

    `wdt=True` to wewnątrzwspólnotowa dostawa towarów: obowiązek powstaje z chwilą
    wystawienia, najpóźniej 15. dnia miesiąca po dostawie (art. 20 ust. 1)."""
    obowiazek = data_obowiazku_vat(
        data_sprzedazy,
        data_wystawienia,
        usluga_budowlana=usluga_budowlana,
        nabywca_rodzaj_id=nabywca_rodzaj_id,
        wewnatrzwspolnotowa_dostawa=wdt,
        usluga_art19a_5pkt4=usluga_art19a_5pkt4,
        termin_platnosci=termin_platnosci,
    )
    return min(obowiazek, data_wystawienia)


def dzien_kursu_vat(
    data_sprzedazy: date,
    data_wystawienia: date,
    *,
    usluga_budowlana: bool,
    nabywca_rodzaj_id: str,
    wdt: bool = False,
    usluga_art19a_5pkt4: bool = False,
    termin_platnosci: date | None = None,
) -> date:
    """Data tabeli NBP, z której musi pochodzić kurs VAT: ostatni dzień roboczy przed
    `dzien_powstania_kursu_vat` (art. 31a ust. 1 i 2 ustawy o VAT)."""
    return ostatni_dzien_roboczy_przed(
        dzien_powstania_kursu_vat(
            data_sprzedazy,
            data_wystawienia,
            usluga_budowlana=usluga_budowlana,
            nabywca_rodzaj_id=nabywca_rodzaj_id,
            wdt=wdt,
            usluga_art19a_5pkt4=usluga_art19a_5pkt4,
            termin_platnosci=termin_platnosci,
        )
    )


def dzien_powstania_kursu_pit(
    data_sprzedazy: date, data_wystawienia: date, *, okresowa: bool = False
) -> date:
    """Dzień uzyskania przychodu w PIT (`momenty.data_przychodu_pit`), przed którym
    liczy się kurs KPiR. Tak jak przy VAT, kurs pochodzi z dnia roboczego przed nim."""
    return data_przychodu_pit(data_sprzedazy, data_wystawienia, okresowa=okresowa)


def dzien_kursu_pit(
    data_sprzedazy: date, data_wystawienia: date, *, okresowa: bool = False
) -> date:
    """Data tabeli NBP dla KPiR: ostatni dzień roboczy przed dniem uzyskania przychodu
    (art. 11a ust. 1 ustawy o PIT)."""
    return ostatni_dzien_roboczy_przed(
        dzien_powstania_kursu_pit(data_sprzedazy, data_wystawienia, okresowa=okresowa)
    )


@dataclass(frozen=True)
class KursNbp:
    """Kurs średni NBP zatwierdzony przez użytkownika dla faktury w walucie
    obcej (art. 31a ustawy o VAT): kurs, numer tabeli A i data jej publikacji.
    Program nie wpisuje go sam — propozycję daje `kursy.nbp.pobierz`."""

    waluta: str
    kurs: Decimal
    tabela: str
    data_publikacji: date

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Z]{3}", self.waluta) or self.waluta == "PLN":
            raise ValueError(f"Kurs NBP dotyczy waluty obcej, otrzymano {self.waluta!r}.")
        if not self.kurs.is_finite() or self.kurs <= 0:
            raise ValueError("Kurs NBP musi być skończoną liczbą dodatnią.")
        # Kurs trafia do `KursWaluty` FA(3): zwykły zapis dziesiętny, do 6 miejsc po
        # przecinku (`fractionDigits=6`, wzorzec `-?([1-9]\d{0,15}|0)(\.\d{1,6})?`).
        if not re.fullmatch(r"(?:[1-9]\d{0,15}|0)(?:\.\d{1,6})?", str(self.kurs)):
            raise ValueError(
                f"Kurs NBP {self.kurs} ma więcej niż 6 miejsc po przecinku albo zapis z wykładnikiem; "
                "KSeF przyjmuje zwykły zapis dziesiętny do 6 miejsc."
            )
        if not re.fullmatch(r"\d{1,3}/A/NBP/\d{4}", self.tabela):
            raise ValueError(
                f"Numer tabeli NBP {self.tabela!r} nie ma kształtu '173/A/NBP/2026'."
            )


#: Stawki, z których liczy się podatek zaliczki wg wzoru z art. 106f ust. 1
#: pkt 3 ustawy o VAT (`K_P = Z_B × S_P / (100 + S_P)`). Zwolnienie (`zw`) nie
#: ma wartości S_P, więc zaliczki na sprzedaż zwolnioną program nie wystawia.
StawkaZaliczki = Literal["23", "8", "5", "0"]
STAWKI_ZALICZKI: tuple[StawkaZaliczki, ...] = get_args(StawkaZaliczki)


@dataclass(frozen=True)
class DaneZaliczki:
    """Otrzymana zapłata dokumentowana fakturą zaliczkową (`RodzajFaktury=ZAL`).

    `kwota_zaplaty` to Z_B (całość albo część zapłaty brutto), `stawka` to
    S_P. Kwota podatku K_P liczy się wyłącznie z tego wzoru; nie przyjmuje
    się jej z zewnątrz, żeby zaliczka i jej rejestr VAT nie mogły się
    rozjechać."""

    kwota_zaplaty: Decimal
    stawka: StawkaZaliczki
    #: Data otrzymania zapłaty (art. 19a ust. 8 ustawy o VAT). Od niej liczy się
    #: okres JPK_V7M, a nie od daty wystawienia, bo zaliczkę można wystawić
    #: później niż w miesiącu wpłaty. Na fakturze to `P_6` (`data_sprzedazy`).
    data_otrzymania: date

    def __post_init__(self) -> None:
        if self.stawka not in STAWKI_ZALICZKI:
            raise ValueError(
                f"Stawka zaliczki {self.stawka!r} nie ma wartości S_P — dopuszczone: "
                f"{STAWKI_ZALICZKI}."
            )
        if self.kwota_zaplaty < 0:
            raise ValueError("Kwota otrzymanej zapłaty (zaliczki) nie może być ujemna.")

    @property
    def kwota_podatku(self) -> Decimal:
        """K_P = Z_B × S_P / (100 + S_P), zaokrąglone do grosza (art. 106f ust. 1 pkt 3).
        S_P w procentach czyta się z rejestru na dzień otrzymania zapłaty."""
        stawka = procent_stawki(self.stawka, self.data_otrzymania) * Decimal("100")
        return _zaokr(self.kwota_zaplaty * stawka / (Decimal("100") + stawka))

    @property
    def netto(self) -> Decimal:
        return self.kwota_zaplaty - self.kwota_podatku


@dataclass(frozen=True)
class ZaliczkaRozliczana:
    """Faktura zaliczkowa (seria ZAL), którą rozlicza faktura ROZ (art. 106f ust. 3
    ustawy o VAT). `numer` i `nr_ksef` wskazują ją w `FakturaZaliczkowa`; `zaliczka`
    niesie kwoty liczone tym samym wzorem co na samej fakturze ZAL."""

    numer: str
    nr_ksef: str | None
    zaliczka: DaneZaliczki


_ZERO3: tuple[Decimal, Decimal, Decimal] = (Decimal("0.00"),) * 3


def _sumy_z_stawek(
    per_stawka: dict[str, tuple[Decimal, Decimal, Decimal]], *, mpp_obowiazkowy: bool = False
) -> Sumy:
    """Sumy dokumentu z gotowych kwot per stawka (netto, VAT, brutto). `mpp_obowiazkowy` podaje
    wołający, bo to on zna kwotę należności tego dokumentu (zaliczka, pozostało do zapłaty)."""
    netto = sum((n for n, _v, _b in per_stawka.values()), Decimal("0.00"))
    vat = sum((v for _n, v, _b in per_stawka.values()), Decimal("0.00"))
    return Sumy(
        per_stawka=per_stawka,
        netto=netto,
        vat=vat,
        brutto=netto + vat,
        mpp_obowiazkowy=mpp_obowiazkowy,
        mpp_obowiazkowy_opis=_opis_mpp(mpp_obowiazkowy),
    )


def podsumuj_rozliczenie(
    pozycje: tuple["PozycjaFaktury", ...],
    zaliczki: tuple[ZaliczkaRozliczana, ...],
    na_dzien: date,
    *,
    nabywca_podatnik: bool,
    kurs: Decimal | None = None,
) -> Sumy:
    """Sumy faktury rozliczeniowej (ROZ, art. 106f ust. 3 ustawy o VAT): kwota pozostała do zapłaty.

    Reguła odejmowania zaliczek liczy się w BRUTTO każdej stawki zamówienia:
    1. `brutto_rem` stawki = brutto zamówienia w tej stawce minus brutto zaliczek w tej stawce.
    2. `brutto_rem < 0`: zaliczki przekraczają zamówienie w tej stawce. To prawdziwe przekroczenie, odmowa.
    3. `brutto_rem == 0`: stawka jest wyczerpana. Jej netto i VAT w ROZ są zerem. Różnica netto i VAT
       między zamówieniem a zaliczkami wynika z zaokrągleń (K_P liczy się z brutto zaliczki, a VAT
       zamówienia z każdej pozycji osobno), więc nie przechodzi do ROZ. Może być co najwyżej po
       jednym groszu na każdą pozycję i zaliczkę tej stawki; większa różnica to odmowa.
    4. `brutto_rem > 0`: netto i VAT zaliczek odejmuje się od netto i VAT zamówienia w tej stawce.
       Gdy któraś z tych różnic wyjdzie ujemna, odmowa: resztka brutto nie rozdziela się na netto i VAT.

    Tak P_15 ROZ równa się sumie brutto stawek z resztą, a P_13_x i P_14_x sumują się do P_15 co do grosza,
    zgodnie z sumami dokumentu. Zaliczki nie przesuwają kwoty między stawkami: każda stawka rozlicza się
    swoją zaliczką."""
    # Tylko kwota brutto zamówienia: P_18A tej sumy nie trafia do dokumentu, więc nabywca nie ma tu znaczenia.
    zamowienie = podsumuj_pozycje(pozycje, na_dzien, nabywca_podatnik=True)
    pozostalo = zamowienie.brutto - sum(
        (z.zaliczka.kwota_zaplaty for z in zaliczki), Decimal("0.00")
    )
    if pozostalo <= 0:
        raise ValueError(
            "Po odjęciu zaliczek nic nie zostaje do zapłaty. Faktura rozliczeniowa "
            "wymaga części, która jeszcze nie została zapłacona."
        )
    zaliczki_per_stawka: dict[str, tuple[Decimal, Decimal, Decimal]] = {}
    for z in zaliczki:
        netto, vat, brutto = zaliczki_per_stawka.get(z.zaliczka.stawka, _ZERO3)
        zaliczki_per_stawka[z.zaliczka.stawka] = (
            netto + z.zaliczka.netto,
            vat + z.zaliczka.kwota_podatku,
            brutto + z.zaliczka.kwota_zaplaty,
        )
    per_stawka: dict[str, tuple[Decimal, Decimal, Decimal]] = {}
    for stawka in sorted(set(zamowienie.per_stawka) | set(zaliczki_per_stawka)):
        netto_zam, vat_zam, brutto_zam = zamowienie.per_stawka.get(stawka, _ZERO3)
        netto_zal, vat_zal, brutto_zal = zaliczki_per_stawka.get(stawka, _ZERO3)
        brutto_rem = brutto_zam - brutto_zal
        if brutto_rem < 0:
            raise ValueError(
                f"Zaliczki w stawce {stawka} są większe niż zamówienie w tej stawce (brutto): "
                f"zamówienie {brutto_zam} zł, zaliczki {brutto_zal} zł. Faktura rozliczeniowa nie może "
                "mieć ujemnej kwoty w stawce: wybierz zaliczki z tej stawki, które mieszczą się w zamówieniu."
            )
        if brutto_rem == 0:
            # Stawka wyczerpana: groszowa różnica netto i VAT z zaokrągleń nie wchodzi do ROZ (patrz docstring, p. 3).
            liczba_elementow = sum(1 for p in pozycje if p.stawka_vat == stawka) + sum(
                1 for z in zaliczki if z.zaliczka.stawka == stawka
            )
            tolerancja = _GROSZ * liczba_elementow
            if abs(netto_zam - netto_zal) > tolerancja or abs(vat_zam - vat_zal) > tolerancja:
                raise ValueError(
                    f"Zaliczki w stawce {stawka} wyczerpują zamówienie w brutto, ale netto albo VAT "
                    f"różnią się o więcej niż zaokrąglenia (netto {netto_zam - netto_zal} zł, VAT "
                    f"{vat_zam - vat_zal} zł). Sprawdź kwoty zaliczek i pozycji tej stawki."
                )
            continue
        wynik = (netto_zam - netto_zal, vat_zam - vat_zal, brutto_rem)
        if wynik[0] < 0 or wynik[1] < 0:
            raise ValueError(
                f"Zaliczki w stawce {stawka} są większe niż zamówienie w tej stawce: reszta "
                f"{brutto_rem} zł brutto nie rozdziela się na netto {wynik[0]} zł i VAT {wynik[1]} zł. "
                "Wybierz zaliczki z tej stawki, które mieszczą się w zamówieniu."
            )
        per_stawka[stawka] = wynik
    # MPP liczy się od należności TEJ faktury (art. 106e ust. 1 pkt 18a: kwota należności ogółem
    # wynikająca z faktury), czyli od pozostało do zapłaty, a nie od zamówienia.
    mpp = _czy_mpp_obowiazkowy(
        any(p.zalacznik_15 for p in pozycje), pozostalo, na_dzien, nabywca_podatnik=nabywca_podatnik, kurs=kurs
    )
    return _sumy_z_stawek(per_stawka, mpp_obowiazkowy=mpp)


def podsumuj_korekte_zaliczki(
    po: DaneZaliczki,
    przed: DaneZaliczki,
    pozycje: tuple["PozycjaFaktury", ...],
    na_dzien: date,
    *,
    nabywca_podatnik: bool,
    kurs: Decimal | None = None,
) -> Sumy:
    """Sumy korekty zaliczki (KOR_ZAL): różnica sum zaliczki po i przed korektą. Każda strona
    liczy K_P ze wzoru na już zaokrąglonych kwotach, więc P_13 + P_14 = P_15 dokładnie, a VAT po
    korekcie zgadza się z tym, co trafia do rejestru."""
    if po.stawka != przed.stawka:
        raise ValueError(f"Korekta zaliczki nie może zmienić stawki ({przed.stawka!r} na {po.stawka!r}).")
    s_po = podsumuj_zaliczke(po, pozycje, na_dzien, nabywca_podatnik=nabywca_podatnik, kurs=kurs)
    s_przed = podsumuj_zaliczke(przed, pozycje, na_dzien, nabywca_podatnik=nabywca_podatnik, kurs=kurs)
    netto = s_po.netto - s_przed.netto
    vat = s_po.vat - s_przed.vat
    brutto = s_po.brutto - s_przed.brutto
    return Sumy(
        per_stawka={po.stawka: (netto, vat, brutto)},
        netto=netto,
        vat=vat,
        brutto=brutto,
        mpp_obowiazkowy=s_po.mpp_obowiazkowy,
        mpp_obowiazkowy_opis=s_po.mpp_obowiazkowy_opis,
    )


def podsumuj_zaliczke(
    zaliczka: DaneZaliczki,
    pozycje: tuple["PozycjaFaktury", ...],
    na_dzien: date,
    *,
    nabywca_podatnik: bool,
    kurs: Decimal | None = None,
) -> Sumy:
    """Sumy faktury zaliczkowej: kwoty ZALICZKI, nie zamówienia. Netto to
    Z_B minus K_P, podatek to K_P, brutto to Z_B. Pozycje zamówienia są
    tylko opisem (art. 106f ust. 1 pkt 4) i do sum nie wchodzą, ale złączone z
    zaliczką decydują o MPP: próg liczy się od Z_B tej zaliczki, nie od zamówienia."""
    netto = zaliczka.netto
    vat = zaliczka.kwota_podatku
    brutto = zaliczka.kwota_zaplaty
    mpp = _czy_mpp_obowiazkowy(
        any(p.zalacznik_15 for p in pozycje), brutto, na_dzien, nabywca_podatnik=nabywca_podatnik, kurs=kurs
    )
    return Sumy(
        per_stawka={zaliczka.stawka: (netto, vat, brutto)},
        netto=netto,
        vat=vat,
        brutto=brutto,
        mpp_obowiazkowy=mpp,
        mpp_obowiazkowy_opis=_opis_mpp(mpp),
    )


@dataclass(frozen=True)
class Podmiot:
    nip: str
    nazwa: str
    adres_l1: str
    adres_l2: str
    kod_kraju: str = "PL"
    #: Jaki identyfikator niesie pole `nip` (przy nabywcy zagranicznym to
    #: numer VAT UE albo inny identyfikator podatkowy, bez prefiksu kraju w
    #: `KodUE`/`KodKraju`, który buduje `faktury.fa3`).
    rodzaj_id: RodzajIdentyfikatora = "nip"

    def __post_init__(self) -> None:
        if self.rodzaj_id not in RODZAJE_IDENTYFIKATORA:
            raise ValueError(f"Nieznany rodzaj identyfikatora {self.rodzaj_id!r}.")
        if self.rodzaj_id == "brak_id":
            # Nabywca bez identyfikatora: z państwa UE (OSS, art. 22a i 28k ustawy o VAT) albo spoza UE, gdy
            # użytkownik jawnie wybrał rodzaj „brak_id”. Program nie wpisuje wypełniacza w miejsce numeru.
            if self.nip:
                raise ValueError("Nabywca bez identyfikatora (BrakID) nie ma NIP. Wybierz rodzaj „nip” albo wyczyść pole.")
        elif self.kod_kraju == "PL" and self.rodzaj_id != "nip":
            raise ValueError("Podmiot krajowy (PL) ma NIP, nie zagraniczny identyfikator.")
        if self.kod_kraju != "PL" and self.rodzaj_id == "nip":
            raise ValueError(
                "Podmiot zagraniczny nie ma NIP: podaj numer VAT UE (nabywca z UE) "
                "albo inny identyfikator podatkowy (spoza UE)."
            )
        if self.rodzaj_id == "vat_ue" and self.kod_kraju not in KRAJE_UE:
            raise ValueError(
                f"Numer VAT UE wymaga kraju z UE, otrzymano {self.kod_kraju!r}."
            )
        if self.rodzaj_id == "vat_ue":
            # Wzorzec NrVatUE z XSD FA(3): 1-12 znaków, cyfry i wielkie litery, bez spacji.
            if not re.fullmatch(r"[0-9A-Z+*]{1,12}", self.nip):
                raise ValueError(
                    f"Numer VAT UE {self.nip!r} ma zły kształt: 1-12 cyfr i wielkich liter, bez spacji i myślników."
                )
            prefiks = prefiks_vat_ue(self.kod_kraju)
            if self.nip.startswith(prefiks):
                raise ValueError(
                    f"Numer VAT UE podaje się bez prefiksu kraju, a {self.nip!r} zaczyna się od {prefiks!r}."
                )

    @property
    def czy_podatnik(self) -> bool:
        """Czy nabywca może być podatnikiem VAT, czyli dostawa jest „na rzecz podatnika” (art. 106e
        ust. 1 pkt 18a ustawy o VAT). Nabywca bez identyfikatora (`brak_id`) nie ma NIP ani numeru VAT UE."""
        return self.rodzaj_id != "brak_id"


#: Rola Podmiot3 dla znacznika JST (XSD `TRolaPodmiotu3`: 8 = jednostka samorządu terytorialnego, odbiorca).
ROLA_PODMIOT3_JST = 8
#: Rola Podmiot3 dla znacznika GV (XSD `TRolaPodmiotu3`: 10 = członek grupy VAT, odbiorca).
ROLA_PODMIOT3_GV = 10


@dataclass(frozen=True)
class PodmiotTrzeci:
    """Podmiot3 FA(3): jednostka podrzędna JST albo członek grupy VAT, któremu udostępnia się fakturę.
    Program wpisuje wyłącznie NIP i nazwę; adres i inne formy identyfikacji nie wchodzą do XML."""

    rola: int
    nip: str
    nazwa: str

    def __post_init__(self) -> None:
        if self.rola not in (ROLA_PODMIOT3_JST, ROLA_PODMIOT3_GV):
            raise ValueError(
                f"Podmiot trzeci ma rolę {ROLA_PODMIOT3_JST} (JST) albo {ROLA_PODMIOT3_GV} (grupa VAT), "
                f"nie {self.rola}."
            )
        if not re.fullmatch(r"[0-9]{10}", self.nip):
            raise ValueError(f"NIP podmiotu trzeciego {self.nip!r} ma 10 cyfr, bez myślników i prefiksu.")
        if not self.nazwa.strip():
            raise ValueError("Podmiot trzeci wymaga nazwy.")
        if len(self.nazwa) > _MAKS_NAZWA_PODMIOTU_TRZECIEGO:
            raise ValueError(
                f"Nazwa podmiotu trzeciego ma najwyżej {_MAKS_NAZWA_PODMIOTU_TRZECIEGO} znaków (TZnakowy512)."
            )


#: Długość nazwy podmiotu trzeciego w FA(3) (`TZnakowy512`).
_MAKS_NAZWA_PODMIOTU_TRZECIEGO = 512


def podmioty_znacznika(tak: bool | None, nip: str, nazwa: str, rola: int, opis: str) -> tuple[PodmiotTrzeci, ...]:
    """Podmiot3 jednego znacznika (JST albo GV) z odpowiedzi „tak”/„nie”. Jedna reguła dla formularza faktury
    i szablonu cyklicznego: `None` to brak odpowiedzi (odmowa, nie „nie”); „tak” wymaga NIP i nazwy, a „nie”
    nie dopuszcza ich wpisania, bo dotyczą wyłącznie faktury dla tej jednostki."""
    if tak is None:
        raise ValueError(f"czy faktura dotyczy {opis}: podaj „tak” albo „nie”. Program tego nie zgaduje.")
    if not tak:
        if nip.strip() or nazwa.strip():
            raise ValueError(f"NIP i nazwa dotyczą wyłącznie faktury dla: {opis}. Przy „nie” wyczyść te pola.")
        return ()
    return (PodmiotTrzeci(rola=rola, nip=nip.strip(), nazwa=nazwa.strip()),)


@dataclass(frozen=True)
class DaneKorekty:
    """Część FA(3) właściwa fakturze korygującej (`RodzajFaktury=KOR`):
    `PrzyczynaKorekty`, `TypKorekty` i `DaneFaKorygowanej` z numerem KSeF
    faktury korygowanej. Program koryguje wyłącznie faktury przyjęte w
    KSeF, więc numer KSeF korygowanej jest zawsze znany (`NrKSeF=1`)."""

    przyczyna: str
    typ: TypKorekty
    data_wystawienia_korygowanej: date
    numer_korygowanej: str
    nr_ksef_korygowanej: str
    #: Jaką fakturę koryguje (wyznacza RodzajFaktury: KOR, KOR_ZAL, KOR_ROZ).
    rodzaj_korygowanej: RodzajKorygowanej = "VAT"
    #: KOR_ZAL: stan zaliczki PRZED korektą (`P_15ZK` i podatek z wzoru). Inne korekty: None.
    zaliczka_przed: DaneZaliczki | None = None
    #: Należność faktury korygowanej przed korektą (brutto całej faktury; KOR_ROZ: kwota pozostała do zapłaty).
    #: Korekta niesie tylko zmienione wiersze, a próg MPP (P_18A) liczy się od należności CAŁEJ faktury po korekcie,
    #: więc wołający podaje ją z dokumentu korygowanego. Dla KOR_ROZ to też `P_15ZK`; dla KOR (FV) `P_15ZK` nie ma.
    #: Zaliczka (KOR_ZAL): None.
    kwota_przed: Decimal | None = None
    #: KOR i KOR_ROZ: czy CAŁE zamówienie (faktura korygowana) ma pozycję z załącznika nr 15 (art. 106e ust. 1 pkt 18a
    #: ustawy o VAT). Korekta niesie tylko zmienione wiersze, więc bez tego P_18A liczyłoby się z części faktury. KOR_ZAL: False.
    zalacznik_15_zamowienia: bool = False

    def __post_init__(self) -> None:
        if not self.przyczyna.strip():
            raise ValueError("Przyczyna korekty nie może być pusta.")
        if self.typ not in TYPY_KOREKTY:
            raise ValueError(f"Nieznany typ korekty {self.typ!r} — dopuszczone: {TYPY_KOREKTY}.")
        if not self.numer_korygowanej.strip() or not self.nr_ksef_korygowanej.strip():
            raise ValueError("Korekta wymaga numeru i numeru KSeF faktury korygowanej.")
        if (self.rodzaj_korygowanej == "ZAL") != (self.zaliczka_przed is not None):
            raise ValueError(
                "Korekta zaliczki (KOR_ZAL) niesie stan zaliczki przed korektą, a inna korekta nie."
            )
        if (self.rodzaj_korygowanej == "ZAL") == (self.kwota_przed is not None):
            raise ValueError(
                "Korekta FV i KOR_ROZ niesie należność faktury przed korektą (próg MPP), a korekta zaliczki nie."
            )


def sprawdz_tryb_stawek(tryb_vat: str, stawki: list[str]) -> None:
    """Tryb VAT a stawki pozycji: zwolnienie z art. 113 niesie wyłącznie `zw`, a tryb `vat` nie niesie `zw`.
    Regułę wołają faktura (`DaneFaktury`) i szablon cykliczny, więc szablon nie przyjmie tego, czego faktura
    by nie wystawiła."""
    if tryb_vat == "zwolniony_113":
        zle = [s for s in stawki if s != "zw"]
        if zle:
            raise ValueError(
                "Faktura w trybie 'zwolniony_113' (art. 113 ustawy o VAT) — "
                f"wszystkie pozycje muszą mieć stawkę 'zw', znaleziono: {zle}"
            )
    elif tryb_vat == "vat" and "zw" in stawki:
        raise ValueError(
            "Faktura w trybie 'vat' nie może mieć pozycji ze stawką 'zw' — "
            "użyj tryb_vat='zwolniony_113', jeśli sprzedaż jest zwolniona."
        )


def _opis_stawek_raportu_kasy() -> str:
    """Stawki raportu kasy do komunikatu: znak % tylko przy liczbach, zw bez niego."""
    return ", ".join(f"{s} %" if s.isdigit() else s for s in STAWKI_RAPORTU_KASY)


def sprawdz_fakture_do_paragonu(faktura_do_paragonu: bool, tryb_vat: str, stawki: Iterable[str]) -> None:
    """Faktura do paragonu w trybie `vat` niesie tylko stawki raportu kasy (23, 8, 5, 0 % i zw).

    Wiersz FP nie wchodzi do sum deklaracji (`jpk.dane`), a kwotę niesie raport kasy RO, który przyjmuje
    `STAWKI_RAPORTU_KASY`. Inna stawka zgubiłaby sprzedaż w obu miejscach. `zw` w trybie `vat` odrzuca dopiero
    `sprawdz_tryb_stawek`. W zwolnieniu (`zwolniony_113`) FP niesie `zw`: zwolniony nie składa JPK_V7M, więc kwota
    nie ginie w deklaracji. Regułę wywołuje przygotowanie
    danych z formularza przed numerem, a nie `DaneFaktury`: faktura zapisana wcześniej musi się dać odtworzyć
    i skorygować."""
    if not faktura_do_paragonu or tryb_vat == "zwolniony_113":
        return
    zle = sorted(set(stawki) - set(STAWKI_RAPORTU_KASY))
    if zle:
        raise ValueError(
            f"Faktura do paragonu ze stawką {', '.join(zle)}: raport kasy nie niesie takiej sprzedaży "
            f"(przyjmuje stawki {_opis_stawek_raportu_kasy()}), więc jej kwota nie trafi do deklaracji "
            "JPK_V7M. Odznacz fakturę do paragonu (FP) i wystaw zwykłą fakturę. Sprzedaży z tej faktury nie "
            "wpisuje się drugi raz z raportu fiskalnego do KPiR (w spółce do ksiąg)."
        )


@dataclass(frozen=True)
class DaneFaktury:
    numer: str
    data_wystawienia: date
    data_sprzedazy: date
    miejsce_wystawienia: str
    sprzedawca: Podmiot
    nabywca: Podmiot
    tryb_vat: TrybVAT
    pozycje: tuple[PozycjaFaktury, ...]
    #: Termin płatności (FA(3) `Fa/Platnosc/TerminPlatnosci/Termin`,
    #: opcjonalny w schemie) — kreator GUI (sekcja "Kreator
    #: wystawiania") go zbiera; `None` pomija cały element `Platnosc`
    #: (patrz `faktury.fa3.buduj_fa3`), zachowując dotychczasowe XML
    #: bajt-w-bajt dla wywołań bez tego pola.
    termin_platnosci: date | None = None
    #: Czy ta faktura dokumentuje usługę budowlaną albo
    # budowlano-montażową. Decyduje o momencie powstania
    #: obowiązku podatkowego w VAT: przy usłudze budowlanej na rzecz
    #: podatnika liczy się data WYSTAWIENIA (art. 19a ust. 5 pkt 3
    #: lit. a), a nie data wykonania z zasady ogólnej.
    #:
    #: To NIE jest to samo co `PozycjaFaktury.zalacznik_15`, mimo że
    #: oba dotyczą robót budowlanych: załącznik nr 15 wyznacza
    #: obowiązkowy mechanizm podzielonej płatności i obejmuje także
    #: to, co nie jest usługą budowlaną w rozumieniu art. 19a.
    #: Domyślnie `False`, czyli zasada ogólna — bezpiecznie wstecz.
    usluga_budowlana: bool = False
    #: Usługa lub dostawa z art. 19a ust. 5 pkt 4 (najem, dzierżawa, leasing, media, telekomunikacja, ochrona,
    #: stała obsługa prawna i biurowa, dystrybucja, energia i gaz). Obowiązek VAT powstaje z wystawieniem faktury,
    #: a przy spóźnieniu z upływem terminu płatności (art. 19a ust. 7). Faktura niesie wtedy okres rozliczeniowy
    #: (`OkresFa`), co wyłącza odmowę z art. 106i ust. 7 (ust. 8). Wymaga `termin_platnosci`; program nie zgaduje daty.
    usluga_art19a_5pkt4: bool = False
    #: Okres rozliczeniowy usługi z art. 19a ust. 5 pkt 4 (`OkresFa/P_6_Od` i `P_6_Do`, art. 106i ust. 8 ustawy o VAT).
    #: Wymagany przy usłudze z art. 19a ust. 5 pkt 4 albo ust. 3 i 4 (`usluga_art19a_ust3_4`), i tylko przy nich.
    #: Program nie wyprowadza go z daty sprzedaży; koniec okresu musi być datą sprzedaży.
    okres_od: date | None = None
    okres_do: date | None = None
    #: Usługa albo dostawa z art. 19a ust. 3 i 4 rozliczana okresami: człowiek wskazuje to jawnie, program nie
    #: zgaduje tego z faktury. Art. 106i ust. 8 ustawy o VAT zwalnia wtedy z limitu 60 dni przed dostawą. Obowiązek
    #: podatkowy zostaje na zasadzie ogólnej (upływ okresu, czyli data sprzedaży), a nie z terminu płatności.
    #: Wymaga okresu od i do; wyklucza się z `usluga_art19a_5pkt4`.
    usluga_art19a_ust3_4: bool = False
    #: Usługa rozliczana w okresach rozliczeniowych (art. 14 ust. 1e PIT): przychód powstaje na koniec okresu,
    #: czyli w dniu sprzedaży na fakturze, a nie z wystawienia.
    usluga_okresowa: bool = False
    #: Dostawa własnego środka trwałego (art. 113 ust. 2 pkt 3). None to brak odpowiedzi, a nie „nie”.
    dostawa_srodka_trwalego: bool | None = None
    #: Metoda kasowa (art. 21 ust. 1 ustawy o VAT): `P_16` = 1 w FA(3). Ustala ją
    #: `faktury.wystaw` z profilu, a nie wpisuje wołający.
    metoda_kasowa: bool = False
    #: Potwierdzenie wywozu towaru poza UE dla nabywcy z UE (art. 2 pkt 8 lit. a ustawy o VAT): eksport 0 EX
    #: do takiego nabywcy wymaga go, bo program nie zgaduje miejsca wysyłki. Dla innych stawek musi być `False`.
    potwierdzenie_wywozu: bool = False
    # Rachunek bankowy do zapłaty — SNAPSHOT z kartoteki
    #: `rachunek_bankowy` (migracja 0026) wzięty w chwili wystawienia
    #: przez `faktury.wystaw.wystaw`, nie żywe wskazanie na kartotekę
    #: (patrz uzasadnienie w migracji 0027). `None` znaczy „nie wiadomo”
    #: — albo faktura sprzed wdrożenia tego pola, albo dane jeszcze nie
    #: zebrane (kreator PRZED wywołaniem `wystaw`, patrz
    #: `faktury.wystaw.WynikWystawienia`) — NIGDY „rachunku nie było”.
    #: `wystaw` odmawia wystawienia NOWEJ faktury bez skonfigurowanego
    #: rachunku domyślnego, więc `None` na fakturze wystawionej od tej
    #: migracji wzwyż nie może się zdarzyć.
    #:
    # Wchodzi do XML wysyłanego do KSeF
    #: (`Fa/Platnosc/RachunekBankowy/NrRB`, `faktury.fa3.buduj_fa3`) —
    #: `Platnosc/RachunekBankowy` istniało w schemie od zawsze
    #: (`minOccurs="0"`), generator po prostu go nie emitował, więc
    #: nabywca pobierający fakturę z KSeF nie widział rachunku, który
    #: widniał na PDF-ie. Też na wizualizacji PDF
    #: (`faktury.wizualizacja.generuj_pdf`) — to samo pole, jedno źródło.
    rachunek_iban: str | None = None
    #: Nazwa banku — może być `None` NIEZALEŻNIE od `rachunek_iban`
    #: (kartoteka `rachunek_bankowy` dopuszcza rachunek bez znanej nazwy
    #: banku), nie tylko gdy `rachunek_iban` też jest `None`.
    rachunek_bank: str | None = None
    #: Faktura korygująca (`RodzajFaktury=KOR`, seria FK) — `None` dla
    #: faktury podstawowej. Pozycje korekty to wiersze FA(3) w kolejności
    #: `NrWierszaFa`: dla każdej korygowanej pozycji najpierw wiersz
    #: `stan_przed=True`, potem wiersz po korekcie (patrz `faktury.fa3`).
    korekta: DaneKorekty | None = None
    #: Waluta faktury (`Fa/KodWaluty`). "PLN" to faktura krajowa bez kursu;
    #: inna waluta wymaga `kurs` i pozycji z `STAWKI_ZAGRANICZNE` (przy zwolnieniu SME: `zw`).
    waluta: str = "PLN"
    #: Kurs NBP zatwierdzony dla faktury w walucie obcej (art. 31a ustawy o VAT):
    #: podstawa VAT i rejestru sprzedaży.
    kurs: KursNbp | None = None
    #: Kurs NBP dla KPiR (art. 11a ust. 1 ustawy o PIT): dzień poprzedzający
    #: dzień uzyskania przychodu. Osobny od `kurs`, bo podstawa inna.
    kurs_pit: KursNbp | None = None
    #: Faktura zaliczkowa (`RodzajFaktury=ZAL`, seria ZAL) — `None` dla
    #: faktury podstawowej i korekty. Gdy ustawiona, sumy faktury są kwotami
    #: zaliczki (`podsumuj_zaliczke`), a pozycje są opisem zamówienia.
    zaliczka: DaneZaliczki | None = None
    #: Faktury zaliczkowe, które rozlicza ta faktura (`RodzajFaktury=ROZ`, seria ROZ).
    #: Pusta krotka dla każdej innej faktury. Pozycje ROZ są PEŁNYM zamówieniem, a sumy
    #: są pomniejszone o te zaliczki (`podsumuj_rozliczenie`).
    rozliczone_zaliczki: tuple[ZaliczkaRozliczana, ...] = ()
    #: Czy nabywca rozlicza podatek (`P_18`, „odwrotne obciążenie”). Wymagane przy np I:
    #: program nie zgaduje, kto rozlicza podatek od usługi poza terytorium kraju. Przy np II
    #: zawsze prawda, więc pole zostaje `None`. Dla pozostałych stawek musi być `None`.
    nabywca_rozlicza_podatek: bool | None = None
    #: Sprzedawca jest drugim w kolejności podatnikiem w uproszczonej procedurze trójstronnej
    #: (art. 135 ust. 1 pkt 4 lit. b i c). Dotyczy wyłącznie WDT; wtedy `P_23` = 1 i art. 136.
    vat_ue_posrednik: bool = False
    #: Numer VAT UE ostatniego w kolejności podatnika (art. 136 ust. 1 pkt 4). Tylko z `vat_ue_posrednik`.
    vat_ue_ostatni: str | None = None
    #: Zwolnienie z art. 113 ust. 9 (rozpoczęcie działalności w roku sprzedaży) zamiast ust. 1.
    #: Tylko dla `zwolniony_113`; wybiera `P_19A`.
    zwolnienie_ust_9: bool = False
    #: Kod państwa członkowskiego, w którym sprzedaż jest zwolniona na podstawie procedury SME
    #: (art. 113b ust. 1 ustawy o VAT). Tylko dla `zwolniony_113`. Numer EX dopisuje
    #: `uslugi.sme.zastosuj_zwolnienie` przed rezerwacją numeru, więc tu bywa `None`.
    zwolnienie_sme_kraj: str | None = None
    #: Numer identyfikacyjny EX z profilu SME. Wypełnia go `uslugi.sme.zastosuj_zwolnienie`.
    zwolnienie_sme_ex: str | None = None
    #: Faktura do paragonu (oznaczenie FP w JPK_V7M): sprzedaż jest już w raporcie kasy (RO),
    #: więc faktura nie zwiększa sum deklaracji. Paragon niesie numer nabywcy (NIP, VAT UE albo identyfikator spoza UE),
    #: a konsument bez identyfikatora; program tego na paragonie nie sprawdza. W trybie `vat` stawka tylko z
    #: `STAWKI_RAPORTU_KASY` (23, 8, 5 i 0 %, zw), w `zwolniony_113` zw. Odmowę wydaje `sprawdz_fakture_do_paragonu`
    #: przy przygotowaniu formularza, nie tutaj, bo stara faktura z bazy też ma się odtworzyć.
    faktura_do_paragonu: bool = False
    #: Znacznik JST (`Podmiot2/JST`): `True` = faktura dotyczy jednostki podrzędnej JST, wtedy `podmiot3`
    #: niesie tę jednostkę z rolą 8. `None` = nie odpowiedziano: `buduj_fa3` odmawia, bo wartość domyślna
    #: byłaby wpisem do urzędu (reguła 5 AGENTS.md).
    jst: bool | None = None
    #: Znacznik członka grupy VAT (`Podmiot2/GV`): `True` = faktura dotyczy członka grupy VAT. Wtedy nabywcą jest
    #: grupa VAT, a `podmiot3` niesie członka z rolą 10 (art. 8c ust. 3 ustawy o VAT). Zasada odpowiedzi jak przy `jst`.
    gv: bool | None = None
    #: Podmioty trzecie (`Podmiot3`) z rolą 8 albo 10, zgodne ze znacznikami (`_sprawdz_znaczniki_podmiotow`).
    podmiot3: tuple[PodmiotTrzeci, ...] = ()
    #: Sumy zapisane w XML dokumentu wystawionego przed migracją 0433 (`faktura_sprzedazy.regula_sum = 1`). Kwoty
    #: stawek i P_15 czyta się z dokumentu, a nie liczy na nowo, bo bieżąca reguła dałaby inne kwoty (ROZ
    #: proporcją brutto, OSS bez podatku państwa w P_15). `None` dla dokumentu wystawionego bieżącą regułą.
    sumy_zapisane: Sumy | None = None

    def __post_init__(self) -> None:
        if not self.pozycje:
            raise ValueError("Faktura musi mieć co najmniej jedną pozycję.")
        if self.usluga_art19a_5pkt4 and self.usluga_budowlana:
            raise ValueError(
                "Usługa budowlana i usługa z art. 19a ust. 5 pkt 4 to różne rodzaje: wybierz jeden znacznik."
            )
        if self.usluga_art19a_ust3_4 and self.usluga_art19a_5pkt4:
            raise ValueError(
                "Usługa z art. 19a ust. 3 i 4 i usługa z art. 19a ust. 5 pkt 4 to różne podstawy: wybierz jedną flagę."
            )
        if self.zaliczka is not None and self.usluga_art19a_5pkt4:
            raise ValueError(
                "Faktura zaliczkowa nie obsługuje znacznika art. 19a ust. 5 pkt 4: zaliczka nie rodzi obowiązku "
                "dla tych usług (art. 19a ust. 8 pkt 2), a ZAL nie ma terminu płatności, od którego program liczy "
                "obowiązek przy wystawieniu faktury. Znacznik ustawia się na fakturze podstawowej albo ROZ."
            )
        if self.zaliczka is not None and self.usluga_art19a_ust3_4:
            raise ValueError(
                "Faktura zaliczkowa nie obsługuje znacznika art. 19a ust. 3 i 4: niesie datę otrzymania zapłaty "
                "(P_6), a nie okres rozliczeniowy usługi. Znacznik ustawia się na fakturze za usługę albo ROZ."
            )
        if self.zaliczka is not None and self.usluga_okresowa:
            raise ValueError(
                "Faktura zaliczkowa nie obsługuje usługi rozliczanej w okresach (art. 14 ust. 1e PIT): zaliczka nie "
                "jest przychodem w KPiR (art. 14 ust. 3 pkt 1). Znacznik ustawia się na fakturze rozliczeniowej ROZ."
            )
        if self.usluga_art19a_5pkt4 and self.termin_platnosci is None:
            raise ValueError(
                "Usługa z art. 19a ust. 5 pkt 4 wymaga terminu płatności: od niego zależy obowiązek VAT, "
                "a program nie zgaduje daty. Podaj termin płatności na fakturze."
            )
        self._sprawdz_walute()
        self._sprawdz_nabywce_wzgledem_stawek()
        self._sprawdz_adnotacje()
        self._sprawdz_okres()
        self._sprawdz_znaczniki_podmiotow()
        if self.rozliczone_zaliczki:
            kor_roz = self.korekta is not None and self.korekta.rodzaj_korygowanej == "ROZ"
            if self.zaliczka is not None or (self.korekta is not None and not kor_roz):
                raise ValueError(
                    "Faktura rozliczeniowa może być co najwyżej korektą faktury rozliczeniowej (KOR_ROZ)."
                )
            if self.tryb_vat != "vat":
                raise ValueError("Faktura rozliczeniowa wymaga trybu VAT (nie zwolnienia art. 113).")
            if not kor_roz and any(p.stan_przed for p in self.pozycje):
                raise ValueError("Faktura rozliczeniowa nie ma wierszy stanu przed korektą.")
            # Odmowa (zaliczki przekraczają zamówienie, nic nie zostaje) pada przy budowie treści ROZ, a nie przy
            # pierwszym odczycie sum. KOR_ROZ niesie tylko zmienione wiersze, więc jej sumy są różnicą wierszy, a stan
            # po korekcie na pełnym zamówieniu sprawdza `faktury.korekta`. Dokument z zapisanymi sumami nie liczy się od nowa.
            if not kor_roz and self.sumy_zapisane is None:
                _ = self._sumy
        if self.zaliczka is not None:
            if self.korekta is not None and self.korekta.rodzaj_korygowanej != "ZAL":
                raise ValueError("Faktura zaliczkowa może być korektą wyłącznie zaliczki (KOR_ZAL).")
            if self.korekta is None and self.zaliczka.kwota_zaplaty == 0:
                raise ValueError(
                    "Faktura zaliczkowa musi mieć dodatnią kwotę zapłaty. Zerową zaliczkę niesie tylko korekta "
                    "KOR_ZAL, która zwraca całość."
                )
            if self.data_sprzedazy != self.zaliczka.data_otrzymania:
                raise ValueError(
                    "Faktura zaliczkowa ma datę sprzedaży (P_6) równą dacie otrzymania "
                    "zapłaty, a nie dacie wystawienia."
                )
            if self.tryb_vat != "vat":
                raise ValueError("Faktura zaliczkowa wymaga trybu VAT (nie zwolnienia art. 113).")
            stawki_zamowienia = {p.stawka_vat for p in self.pozycje}
            if self.zaliczka.stawka not in stawki_zamowienia:
                raise ValueError(
                    f"Zaliczka ma stawkę {self.zaliczka.stawka}, a zamówienie: {', '.join(sorted(stawki_zamowienia))}. "
                    "Zaliczkę opodatkowuje się stawką towaru albo usługi, na którą wpłynęła."
                )
        if self.korekta is not None and (self.korekta.rodzaj_korygowanej == "ZAL") != (self.zaliczka is not None):
            raise ValueError("Korekta zaliczki (KOR_ZAL) niesie nową zaliczkę, a inna korekta nie.")
        if self.korekta is not None and (self.korekta.rodzaj_korygowanej == "ROZ") != bool(
            self.rozliczone_zaliczki
        ):
            raise ValueError(
                "Korekta faktury rozliczeniowej (KOR_ROZ) niesie zaliczki do rozliczenia, a inna korekta nie."
            )
        if self.korekta is None and any(p.stan_przed for p in self.pozycje):
            raise ValueError(
                "Wiersz „stan przed korektą” (StanPrzed) jest dozwolony wyłącznie "
                "w fakturze korygującej."
            )
        if self.korekta is not None and not any(p.stan_przed for p in self.pozycje):
            raise ValueError(
                "Faktura korygująca musi mieć co najmniej jeden wiersz stanu przed korektą."
            )
        sprawdz_tryb_stawek(self.tryb_vat, [p.stawka_vat for p in self.pozycje])

    @property
    def czy_wdt(self) -> bool:
        """Faktura dokumentuje wewnątrzwspólnotową dostawę towarów (stawka 0 WDT)."""
        return any(p.stawka_vat == "0 WDT" for p in self.pozycje)

    @property
    def czy_odwrotne_obciazenie(self) -> bool:
        """Podatek rozlicza nabywca, więc na fakturze jest napis „odwrotne obciążenie”
        (art. 106e ust. 1 pkt 18) i P_18 = 1. Przy np II zawsze (art. 100 ust. 1 pkt 4);
        przy np I tylko gdy użytkownik wskazał, że nabywca rozlicza podatek."""
        if any(p.stawka_vat == "np II" for p in self.pozycje):
            return True
        return self.nabywca_rozlicza_podatek is True

    @property
    def wymaga_prefiksu_pl(self) -> bool:
        """NIP sprzedawcy idzie z kodem PL (`PrefiksPodatnika`) przy WDT i np II (art. 97 ust. 10
        pkt 2 i 3 ustawy o VAT, art. 106e ust. 1 pkt 4 i 24 lit. a) oraz przy pośredniku
        w procedurze trójstronnej (art. 136 ust. 1 pkt 3)."""
        stawki = {p.stawka_vat for p in self.pozycje}
        return bool({"0 WDT", "np II"} & stawki) or self.vat_ue_posrednik

    @property
    def adnotacje_posrednika(self) -> tuple[tuple[str, str], ...]:
        """Pary `(klucz, wartość)` DodatkowyOpis dla pośrednika (art. 136 ust. 1 pkt 1, 2 i 4).
        Numer z pkt 3 idzie prefiksem PL w `Podmiot1`, nie tutaj."""
        if not self.vat_ue_posrednik:
            return ()
        return (
            (KLUCZ_ADNOTACJA_POSREDNIKA, TEKST_ADNOTACJI_POSREDNIKA),
            (KLUCZ_STWIERDZENIE_POSREDNIKA, TEKST_STWIERDZENIA_POSREDNIKA),
            (KLUCZ_NR_VAT_UE_OSTATNIEGO, str(self.vat_ue_ostatni)),
        )

    @property
    def ostrzezenia_terminu(self) -> tuple[str, ...]:
        """Faktura wystawiona po terminie z art. 106i ust. 1 i 3. Ostrzeżenie, nie odmowa: wynik
        niesie informację o spóźnieniu, a to, czy fakturę wystawić, rozstrzyga użytkownik.
        Korekta wystawiana jest w innym momencie niż faktura podstawowa, więc jej nie dotyczy."""
        if self.korekta is not None:
            return ()
        if self.usluga_art19a_5pkt4:
            termin = self.termin_platnosci
        else:
            termin = termin_wystawienia_faktury(
                self.data_sprzedazy,
                usluga_budowlana=self.usluga_budowlana,
                nabywca_rodzaj_id=self.nabywca.rodzaj_id,
            )
        if termin is None or self.data_wystawienia <= termin:
            return ()
        return (
            f"faktura wystawiona {self.data_wystawienia.isoformat()} po terminie "
            f"{termin.isoformat()} (art. 106i ustawy o VAT, dostawa lub wykonanie "
            f"{self.data_sprzedazy.isoformat()}).",
        )

    @property
    def ostrzezenia_vat_ue(self) -> tuple[str, ...]:
        """Ostrzeżenia przy stawkach 0 WDT i np II oraz przy zwolnieniu dla nabywcy z numerem VAT UE.
        Program nie składa informacji podsumowującej i nie sprawdza numeru VAT UE w VIES, więc może tylko
        przypomnieć o tym obowiązku: art. 100 ust. 1 pkt 1 i 4 oraz ust. 3 ustawy o VAT (termin: 25. dzień
        miesiąca następującego po okresie). Stawka 0% WDT zależy też od rejestracji sprzedawcy jako podatnika
        VAT UE (art. 42 ust. 1). Zwolnienie dla takiego nabywcy program przyjmuje, bo nie odróżnia towaru
        od usługi, więc tylko ostrzega."""
        ostrzezenia: list[str] = []
        if self.czy_wdt:
            ostrzezenia.append(
                "faktura z 0 WDT: stawka 0% wymaga, że sprzedawca jest zarejestrowany jako podatnik VAT UE "
                "i nabywca ma ważny numer VAT UE (art. 42 ust. 1 ustawy o VAT). Program tego nie sprawdza w VIES."
            )
        if any(p.stawka_vat == "np II" for p in self.pozycje):
            ostrzezenia.append(
                "faktura z np II (usługa z art. 28b): podatek rozlicza nabywca, a program nie sprawdza rejestracji."
            )
        if ostrzezenia:
            ostrzezenia.append(
                "informację podsumowującą VAT UE składasz sam (art. 100 ust. 1 pkt 1 i 4 ustawy o VAT), "
                "do 25. dnia miesiąca następującego po okresie (art. 100 ust. 3)."
            )
        if self.tryb_vat == "zwolniony_113" and self.nabywca.rodzaj_id == "vat_ue":
            ostrzezenia.append(
                "faktura zwolniona z art. 113 ust. 1 dla nabywcy z numerem VAT UE. Program nie wie, czy to "
                "towar czy usługa. Przy usłudze dla podatnika z UE miejscem świadczenia jest kraj nabywcy "
                "(art. 28b ust. 1 ustawy o VAT), więc właściwa jest stawka „np”, a nie zwolnienie. Przy dostawie "
                "towaru zwolnienie z art. 113 jest poprawne."
            )
        return tuple(ostrzezenia)

    def _sprawdz_znaczniki_podmiotow(self) -> None:
        """Znaczniki JST i GV zgodne z `Podmiot3`: „tak” wymaga podmiotu z właściwą rolą, „nie” takiego podmiotu
        nie dopuszcza, a brak odpowiedzi (`None`) przechodzi tu, bo odmawia `buduj_fa3` przed rezerwacją numeru.
        Podmiot z rolą bez odpowiadającego znacznika to błąd dokumentu."""
        role = [p.rola for p in self.podmiot3]
        if len(role) != len(set(role)):
            raise ValueError("Ta sama rola Podmiot3 występuje dwa razy: jeden podmiot na rolę.")
        for znacznik, rola, nazwa in ((self.jst, ROLA_PODMIOT3_JST, "JST"), (self.gv, ROLA_PODMIOT3_GV, "GV")):
            jest_podmiot = rola in role
            if znacznik is True and not jest_podmiot:
                raise ValueError(
                    f"Znacznik {nazwa} „tak” wymaga podmiotu trzeciego z rolą {rola}, żeby udostępnić fakturę. "
                    "Podaj jego NIP i nazwę."
                )
            if znacznik is False and jest_podmiot:
                raise ValueError(f"Podmiot trzeci z rolą {rola} wymaga znacznika {nazwa} „tak”.")
            if znacznik is None and jest_podmiot:
                raise ValueError(f"Podmiot trzeci z rolą {rola} wymaga odpowiedzi na znacznik {nazwa}.")
        # Przy GV nabywcą jest grupa VAT, więc członek z Podmiot3 nie może mieć NIP nabywcy (art. 8c ust. 3 ustawy o VAT).
        if self.gv is True and any(p.rola == ROLA_PODMIOT3_GV and p.nip == self.nabywca.nip for p in self.podmiot3):
            raise ValueError(
                "Przy GV nabywcą jest grupa VAT, a członek idzie do Podmiot3 z rolą 10: NIP członka nie może być "
                "NIP nabywcy."
            )

    def _sprawdz_adnotacje(self) -> None:
        """Pola, które człowiek musi wskazać albo które nie mają sensu dla tej faktury.
        Brak wskazania przy np I to odmowa, nie domyślne „nie”."""
        stawki = {p.stawka_vat for p in self.pozycje}
        if "np I" in stawki and self.nabywca_rozlicza_podatek is None:
            raise ValueError(
                "Faktura z np I wymaga wskazania, czy nabywca rozlicza podatek (odwrotne obciążenie, "
                "art. 106e ust. 1 pkt 18 ustawy o VAT). Program tego nie zgaduje."
            )
        if "np I" not in stawki and self.nabywca_rozlicza_podatek is not None:
            raise ValueError("Wskazanie, kto rozlicza podatek, dotyczy wyłącznie faktury z np I.")
        if self.vat_ue_posrednik:
            if stawki != {"0 WDT"}:
                raise ValueError(
                    "Pośrednik w uproszczonej procedurze trójstronnej dotyczy wyłącznie faktury z samą WDT "
                    "(art. 135 ust. 1 pkt 4 ustawy o VAT)."
                )
            if self.nabywca.rodzaj_id != "vat_ue":
                raise ValueError(
                    "Pośrednik wystawia fakturę pierwszemu nabywcy z numerem VAT UE (art. 136 ust. 1)."
                )
            if self.vat_ue_ostatni is None or not re.fullmatch(r"[A-Z]{2}[0-9A-Z]{2,12}", self.vat_ue_ostatni):
                raise ValueError(
                    "Pośrednik musi podać numer VAT UE ostatniego w kolejności podatnika "
                    "(art. 136 ust. 1 pkt 4 ustawy o VAT), np. DE123456789."
                )
            if self.korekta is not None or self.zaliczka is not None or self.rozliczone_zaliczki:
                raise ValueError(
                    "Faktura pośrednika w procedurze trójstronnej jest zwykłą fakturą WDT, "
                    "bez korekty i bez zaliczek."
                )
        elif self.vat_ue_ostatni is not None:
            raise ValueError("Numer VAT UE ostatniego w kolejności dotyczy wyłącznie pośrednika.")
        if self.zwolnienie_ust_9 and self.tryb_vat != "zwolniony_113":
            raise ValueError("Podstawa z art. 113 ust. 9 dotyczy wyłącznie faktury zwolnionej.")
        if self.zwolnienie_sme_kraj is not None:
            if self.tryb_vat != "zwolniony_113":
                raise ValueError("Zwolnienie SME (art. 113b ust. 1) wymaga trybu zwolnienia z art. 113.")
            if len(self.zwolnienie_sme_kraj) != 2 or not self.zwolnienie_sme_kraj.isupper():
                raise ValueError(f"Kod państwa SME {self.zwolnienie_sme_kraj!r} to dwie wielkie litery.")

    def _sprawdz_okres(self) -> None:
        """Okres rozliczeniowy (`OkresFa`) dotyczy wyłącznie usługi z art. 19a ust. 5 pkt 4 (art. 106i ust. 8
        ustawy o VAT). Przy tej usłudze program nie zgaduje okresu: musi być jawny początek i koniec, a koniec to
        data sprzedaży, bo XML niesie okres zamiast `P_6` i schemat FA(3) nie łączy obu. Początek nie może być
        później niż koniec."""
        okresowa = self.usluga_art19a_5pkt4 or self.usluga_art19a_ust3_4
        if self.okres_od is None and self.okres_do is None:
            if okresowa:
                raise ValueError(
                    "Usługa z art. 19a ust. 3 i 4 albo ust. 5 pkt 4 wymaga okresu rozliczeniowego: podaj początek "
                    "i koniec okresu. Program nie zgaduje okresu z daty sprzedaży."
                )
            return
        if not okresowa:
            raise ValueError(
                "Okres rozliczeniowy (OkresFa) dotyczy wyłącznie usługi z art. 19a ust. 3 i 4 albo ust. 5 pkt 4 "
                "ustawy o VAT."
            )
        if self.okres_od is None or self.okres_do is None:
            raise ValueError("Okres rozliczeniowy wymaga początku i końca: podaj oba.")
        if self.okres_od > self.okres_do:
            raise ValueError(
                f"Początek okresu {self.okres_od.isoformat()} jest później niż koniec "
                f"{self.okres_do.isoformat()}."
            )
        if self.okres_do != self.data_sprzedazy:
            raise ValueError(
                f"Koniec okresu {self.okres_do.isoformat()} musi być datą sprzedaży "
                f"{self.data_sprzedazy.isoformat()}: przy usłudze okresowej z art. 19a okres zastępuje P_6."
            )

    def sprawdz_wyprzedzenie_wystawienia(self) -> None:
        """Art. 106i ust. 7 ustawy o VAT: faktury nie wystawia się wcześniej niż 60. dnia przed dostawą
        albo przed otrzymaniem zapłaty. Wyjątek z ust. 8: usługa z art. 19a ust. 3 i 4 albo ust. 5 pkt 4 niesie okres
        rozliczeniowy, a bez okresu nie ma wyjątku (`_sprawdz_okres` każe go podawać). Kontrola idzie PRZY
        WYSTAWIANIU (`faktury.wystaw`, przed rezerwacją numeru), a nie przy odtwarzaniu faktury z XML: stara
        faktura zostaje taka, jaką wystawiono. Literówka w roku daty sprzedaży to właśnie ten przypadek:
        bez tej kontroli faktura trafia do KSeF."""
        if self.usluga_art19a_5pkt4 or self.usluga_art19a_ust3_4:
            return
        dni = (self.data_sprzedazy - self.data_wystawienia).days
        if dni > 60:
            # Odmowa domenowa (`BladProgramuError`), a nie gołe ValueError: CLI zamienia ją na komunikat z kodem 1.
            raise NieprawidloweDaneError(
                f"Data sprzedaży {self.data_sprzedazy.isoformat()} jest {dni} dni po dacie wystawienia "
                f"{self.data_wystawienia.isoformat()}. Faktury nie wystawia się wcześniej niż 60. dnia przed "
                "dostawą albo otrzymaniem zapłaty (art. 106i ust. 7 ustawy o VAT). Sprawdź datę sprzedaży "
                "albo datę wystawienia.",
                kod="faktury.wyprzedzenie_wystawienia",
            )

    def _sprawdz_walute(self) -> None:
        if not re.fullmatch(r"[A-Z]{3}", self.waluta):
            raise ValueError(f"Kod waluty {self.waluta!r} nie jest trzyliterowym kodem ISO 4217.")
        if self.waluta == "PLN":
            if self.kurs is not None or self.kurs_pit is not None:
                raise ValueError("Faktura w PLN nie ma kursów NBP.")
            return
        # Kurs KPiR usługi okresowej (art. 14 ust. 1e PIT) bierze się z tabeli dnia przed końcem okresu. Gdy ta
        # tabela jeszcze nie istnieje w dniu wystawienia, faktura idzie bez kursu KPiR, a kurs dopisuje się przy księgowaniu
        # po końcu okresu (`kurs uzupelnij --sprzedaz`). Kurs VAT zostaje wymagany zawsze.
        oczekiwany_pit = dzien_kursu_pit(self.data_sprzedazy, self.data_wystawienia, okresowa=self.usluga_okresowa)
        kurs_pit_odlozony = self.usluga_okresowa and oczekiwany_pit > self.data_wystawienia
        if self.kurs is None or (self.kurs_pit is None and not kurs_pit_odlozony):
            raise ValueError(
                f"Faktura w walucie {self.waluta} wymaga dwóch kursów NBP: do VAT "
                "(art. 31a ustawy o VAT) i do KPiR (art. 11a ustawy o PIT)."
            )
        for kurs in (k for k in (self.kurs, self.kurs_pit) if k is not None):
            if kurs.waluta != self.waluta:
                raise ValueError(
                    f"Kurs dotyczy waluty {kurs.waluta}, a faktura jest w {self.waluta}."
                )
        # Kurs VAT: tabela z ostatniego dnia roboczego przed dniem powstania
        # obowiązku podatkowego albo wystawienia faktury (art. 31a ust. 1 i 2).
        # WDT ma własną regułę obowiązku (art. 20 ust. 1), więc faktura z WDT
        # musi być jednorodna: samą WDT albo bez niej.
        wdt = self.czy_wdt
        if wdt and any(p.stawka_vat != "0 WDT" for p in self.pozycje):
            raise ValueError(
                "Faktura z WDT (stawka 0 WDT) nie może mieć innych stawek w tej samej "
                "fakturze: obowiązek WDT (art. 20 ust. 1 ustawy o VAT) liczy się inaczej "
                "niż dla pozostałych czynności, a kurs jest jeden."
            )
        oczekiwany_vat = dzien_kursu_vat(
            self.data_sprzedazy,
            self.data_wystawienia,
            usluga_budowlana=self.usluga_budowlana,
            nabywca_rodzaj_id=self.nabywca.rodzaj_id,
            wdt=wdt,
            usluga_art19a_5pkt4=self.usluga_art19a_5pkt4,
            termin_platnosci=self.termin_platnosci,
        )
        if self.kurs.data_publikacji != oczekiwany_vat:
            raise ValueError(
                f"Kurs VAT musi pochodzić z tabeli NBP z dnia {oczekiwany_vat.isoformat()} "
                "(ostatni dzień roboczy przed dniem powstania obowiązku podatkowego albo "
                "wystawienia faktury, art. 31a ust. 1 i 2 ustawy o VAT), a podano tabelę "
                f"z dnia {self.kurs.data_publikacji.isoformat()}."
            )
        # Kurs KPiR: tabela z ostatniego dnia roboczego przed dniem uzyskania
        # przychodu (art. 11a ust. 1 ustawy o PIT).
        if self.kurs_pit is not None and self.kurs_pit.data_publikacji != oczekiwany_pit:
            raise ValueError(
                f"Kurs KPiR musi pochodzić z tabeli NBP z dnia {oczekiwany_pit.isoformat()} "
                "(ostatni dzień roboczy przed dniem uzyskania przychodu, art. 11a ust. 1 "
                f"ustawy o PIT), a podano tabelę z dnia {self.kurs_pit.data_publikacji.isoformat()}."
            )
        if self.korekta is not None:
            raise ValueError("Korekta faktury w walucie obcej nie jest jeszcze obsługiwana.")
        # Zwolnienie SME (art. 113b ust. 1) to nie zwolnienie z art. 113 i nie zależy od waluty: limit liczy się
        # w euro kursem EBC (`uslugi.sme`), a zwolniona sprzedaż nie ma podatku do przeliczenia. Dla niego jedyną
        # stawką w walucie obcej jest `zw`. Zwolnienie krajowe z art. 113 w walucie obcej nadal odmawia.
        sme = self.zwolnienie_sme_kraj is not None
        if self.tryb_vat != "vat" and not sme:
            raise ValueError("Faktura w walucie obcej wymaga trybu VAT, nie zwolnienia z art. 113.")
        dozwolone = ("zw",) if sme else STAWKI_ZAGRANICZNE
        zle = sorted({p.stawka_vat for p in self.pozycje if p.stawka_vat not in dozwolone})
        if zle:
            raise ValueError(
                f"Faktura w walucie obcej przyjmuje tylko stawki {list(dozwolone)}, "
                f"a podano {zle}. Stawki z podatkiem w walucie obcej nie są obsługiwane."
            )
        if any(p.zalacznik_15 for p in self.pozycje):
            raise ValueError(
                "Załącznik nr 15 w fakturze w walucie obcej nie jest obsługiwany "
                "(próg MPP liczy się w złotych)."
            )

    def _sprawdz_nabywce_wzgledem_stawek(self) -> None:
        stawki = {p.stawka_vat for p in self.pozycje}
        nabywca = self.nabywca
        if "0 WDT" in stawki and nabywca.rodzaj_id != "vat_ue":
            raise ValueError(
                "WDT (stawka 0 WDT, art. 42 ustawy o VAT) wymaga nabywcy z numerem VAT UE."
            )
        if self.potwierdzenie_wywozu and "0 EX" not in stawki:
            raise ValueError(
                "Potwierdzenie wywozu dotyczy tylko stawki 0 EX (eksport poza UE). Bez niej flaga nie ma "
                "czego potwierdzać, więc zostaje odrzucona."
            )
        if "0 EX" in stawki:
            # Eksport to dostawa wysyłana poza UE przez dostawcę albo na jego rzecz (art. 2 pkt 8 lit. a ustawy
            # o VAT), więc nabywca z UE też może go mieć. Program nie zgaduje wywozu: bez flagi odmawia.
            if nabywca.kod_kraju not in KRAJE_UE:
                poprawny = nabywca.rodzaj_id == "nr_id"
            else:
                poprawny = self.potwierdzenie_wywozu and nabywca.rodzaj_id == "vat_ue"
            if not poprawny:
                raise ValueError(
                    "Eksport (stawka 0 EX, art. 41 ust. 4 ustawy o VAT) wymaga nabywcy spoza UE "
                    "z identyfikatorem podatkowym (NrID) albo nabywcy z UE z numerem VAT UE i potwierdzeniem "
                    "wywozu poza UE (art. 2 pkt 8 lit. a ustawy o VAT)."
                )
        if {"np I", "np II"} & stawki and nabywca.kod_kraju == "PL":
            raise ValueError("Stawki np I i np II dotyczą nabywcy spoza Polski.")
        if "np II" in stawki and (nabywca.rodzaj_id != "vat_ue" or nabywca.kod_kraju not in KRAJE_UE):
            raise ValueError(
                "Stawka np II (art. 100 ust. 1 pkt 4 ustawy o VAT) dotyczy usług na rzecz "
                "podatnika z numerem VAT UE z innego państwa członkowskiego. Dla pozostałych "
                "nabywców zagranicznych właściwa jest np I."
            )

    def _netto_w_zlotych(self, kurs: KursNbp | None) -> dict[str, Decimal]:
        netto = {stawka: n for stawka, (n, _vat) in self.sumy_per_stawka().items()}
        if kurs is None:
            return netto
        return {stawka: przelicz_na_pln(n, kurs.kurs) for stawka, n in netto.items()}

    def netto_pln_per_stawka(self) -> dict[str, Decimal]:
        """Podstawa opodatkowania per stawka w złotych, po kursie VAT. Ten sam
        wzór liczy rejestr VAT (`rejestr_vat.model`), więc faktura i rejestr
        nie rozjadą się o grosz."""
        return self._netto_w_zlotych(self.kurs)

    @property
    def netto_pln(self) -> Decimal:
        """Podstawa w złotych po kursie VAT (rejestr sprzedaży)."""
        return sum(self.netto_pln_per_stawka().values(), Decimal("0.00"))

    def vat_pln_per_stawka(self) -> dict[str, Decimal]:
        """Podatek per stawka w złotych po kursie VAT. Art. 106e ust. 11 ustawy o VAT:
        kwoty podatku w walucie obcej wykazuje się w złotych po zasadach przeliczania
        podstawy. Ten sam wzór liczy rejestr VAT. Dla PLN to kwoty faktury."""
        vat = {stawka: v for stawka, (_netto, v) in self.sumy_per_stawka().items()}
        if self.kurs is None:
            return vat
        return {stawka: przelicz_na_pln(v, self.kurs.kurs) for stawka, v in vat.items()}

    @property
    def vat_pln(self) -> Decimal:
        """Podatek w złotych (suma per stawka); dla PLN równy `vat`."""
        if self.kurs is None:
            return self.vat
        return sum(self.vat_pln_per_stawka().values(), Decimal("0.00"))

    @property
    def netto_pln_kpir(self) -> Decimal | None:
        """Przychód do KPiR w złotych, po kursie KPiR (art. 11a ustawy o PIT).
        Dla ROZ to pełne netto zamówienia, nie pozostała część z sum faktury:
        zaliczka nie jest przychodem (art. 14 ust. 3 pkt 1 ustawy o PIT), a
        przychód powstaje przy wykonaniu usługi — suma faktury ROZ jest już
        pomniejszona o zaliczki i ta idzie do VAT (art. 106f ust. 3).

        `None`, gdy faktura w walucie nie ma jeszcze kursu KPiR (usługa okresowa wystawiona przed końcem okresu):
        netto w walucie obcej nie jest kwotą KPiR, więc nie wolno go tu zwracać."""
        if self.rozliczone_zaliczki:
            return self.netto_do_przychodu
        if self.kurs_pit is None and self.waluta != "PLN":
            return None
        return sum(self._netto_w_zlotych(self.kurs_pit).values(), Decimal("0.00"))

    @property
    def sumy(self) -> Sumy:
        """Sumy dokumentu, wspólne dla XML, PDF i rejestru VAT."""
        return self._sumy

    @property
    def _sumy(self) -> Sumy:
        """Deleguje do `podsumuj_pozycje` (albo do `podsumuj_zaliczke` dla faktury
        zaliczkowej) — JEDYNE miejsce
        liczące sumy i regułę MPP, żeby ścieżka `wystaw`/`fa3` (poniższe
        właściwości) i szew „przygotuj / wyślij" w GUI nie miały dwóch
        niezależnych implementacji tej samej arytmetyki."""
        if self.sumy_zapisane is not None:
            return self.sumy_zapisane
        # Kurs VAT przelicza brutto z waluty na złote tylko do progu MPP. Waluta obca bez kursu
        # odrzucana jest w `_sprawdz_walute`, więc tu `kurs` bywa `None` tylko dla PLN.
        kurs = None if self.kurs is None else self.kurs.kurs
        # Nabywca bez identyfikatora (`brak_id`) nie jest podatnikiem: P_18A = "2" przy każdym rodzaju faktury.
        podatnik = self.nabywca.czy_podatnik
        if self.korekta is not None and self.korekta.rodzaj_korygowanej == "ZAL":
            assert self.zaliczka is not None and self.korekta.zaliczka_przed is not None
            return podsumuj_korekte_zaliczki(
                self.zaliczka,
                self.korekta.zaliczka_przed,
                self.pozycje,
                self.data_sprzedazy,
                nabywca_podatnik=podatnik,
                kurs=kurs,
            )
        if self.korekta is not None and self.korekta.rodzaj_korygowanej in ("VAT", "ROZ"):
            # KOR (FV) i KOR_ROZ: sumy to różnica zmienionych wierszy (po minus przed, `stan_przed`). P_18A liczy się
            # od należności CAŁEJ faktury po korekcie (kwota przed korektą plus różnica), bo o progu MPP decyduje
            # należność, a nie jej część. Zaliczek te korekty nie przeliczają.
            assert self.korekta.kwota_przed is not None
            roznica = podsumuj_pozycje(self.pozycje, self.data_sprzedazy, nabywca_podatnik=podatnik, kurs=kurs)
            mpp = _czy_mpp_obowiazkowy(
                self.korekta.zalacznik_15_zamowienia,
                self.korekta.kwota_przed + roznica.brutto,
                self.data_sprzedazy,
                nabywca_podatnik=podatnik,
                kurs=kurs,
            )
            return replace(roznica, mpp_obowiazkowy=mpp, mpp_obowiazkowy_opis=_opis_mpp(mpp))
        if self.rozliczone_zaliczki:
            return podsumuj_rozliczenie(
                self.pozycje, self.rozliczone_zaliczki, self.data_sprzedazy, nabywca_podatnik=podatnik, kurs=kurs
            )
        if self.zaliczka is not None:
            return podsumuj_zaliczke(
                self.zaliczka, self.pozycje, self.data_sprzedazy, nabywca_podatnik=podatnik, kurs=kurs
            )
        return podsumuj_pozycje(
            self.pozycje,
            self.data_sprzedazy,
            nabywca_podatnik=podatnik,
            kurs=kurs,
        )

    @property
    def netto(self) -> Decimal:
        return self._sumy.netto

    @property
    def netto_do_przychodu(self) -> Decimal:
        """Netto wchodzące do KPiR (art. 14 ust. 3 pkt 1 ustawy o PIT). Zaliczka nie
        jest przychodem, więc dla ZAL i KPiR nie dotyczy. Przychodem jest pełna
        wartość wykonanej usługi, czyli dla ROZ pełne netto zamówienia, a nie
        pozostała część z sum faktury (ta idzie do VAT)."""
        if self.rozliczone_zaliczki:
            return podsumuj_pozycje(
                self.pozycje, self.data_sprzedazy, nabywca_podatnik=self.nabywca.czy_podatnik
            ).netto
        return self.netto

    @property
    def vat(self) -> Decimal:
        return self._sumy.vat

    @property
    def vat_panstwa(self) -> Decimal:
        """Podatek od wartości dodanej państwa konsumenta (OSS, IOSS) w walucie faktury."""
        return self._sumy.vat_panstwa

    @property
    def brutto(self) -> Decimal:
        return self._sumy.brutto

    @property
    def brutto_pln(self) -> Decimal:
        """Brutto w złotych po kursie VAT: podstawa i VAT jak w rejestrze, podatek państwa (OSS) tym samym kursem.
        Dla PLN to kwota faktury."""
        if self.kurs is None:
            return self.brutto
        return self.netto_pln + self.vat_pln + przelicz_na_pln(self.vat_panstwa, self.kurs.kurs)

    @property
    def czy_mpp_obowiazkowy(self) -> bool:
        """P_18A = "1": jakakolwiek pozycja ma
        `zalacznik_15=True` ORAZ wartość BRUTTO CAŁEJ FAKTURY przekracza
        próg MPP z rejestru reguł (`VAT_PROG_MPP_BRUTTO`) dotyczy sumy brutto całej
        faktury ("kwota należności ogółem"), nie samych pozycji z
        załącznika 15 (patrz `rejestr_regul.VAT_PROG_MPP_BRUTTO`)."""
        return self._sumy.mpp_obowiazkowy

    @property
    def kwota_przed_korekty(self) -> Decimal | None:
        """`P_15ZK`: kwota zapłaty przed korektą (KOR_ZAL) albo kwota pozostała do zapłaty
        przed korektą (KOR_ROZ, art. 106f ust. 3). `None` dla korekty FV i dla nie-korekt."""
        if self.korekta is None:
            return None
        if self.korekta.rodzaj_korygowanej == "ZAL":
            assert self.korekta.zaliczka_przed is not None
            return self.korekta.zaliczka_przed.kwota_zaplaty
        if self.korekta.rodzaj_korygowanej == "ROZ":
            assert self.korekta.kwota_przed is not None
            return self.korekta.kwota_przed
        return None

    def sumy_per_stawka(self) -> dict[str, tuple[Decimal, Decimal]]:
        """{stawka: (suma_netto, suma_vat)} tylko dla stawek faktycznie
        użytych — potrzebne do wypełnienia grup P_13_x/P_14_x."""
        return {
            stawka: (netto, vat)
            for stawka, (netto, vat, _brutto) in self._sumy.per_stawka.items()
        }

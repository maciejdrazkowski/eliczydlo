"""Model danych faktury sprzedaży: pozycje, nagłówek, sumy per stawka
VAT. Struktura odpowiada wprost polom FA(3) potrzebnym w `faktury/fa3.py`
.

Status VAT sprzedawcy jest PARAMETREM (`tryb_vat`), nie stałą wpisaną w
kod: podatnik niezarejestrowany jako VAT czynny (status z białej listy:
`statusVat: "Niezarejestrowany"`) ma tryb `zwolniony_113`. Po VAT-R
przełącznik to `tryb_vat="vat"`, bez zmiany kodu.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

TrybVAT = Literal["vat", "zwolniony_113"]

#: `Fa/TypKorekty` FA(3) (`TTypKorekty` w schemie): 1 — korekta skutkująca
#: w dacie ujęcia faktury pierwotnej, 2 — w dacie wystawienia faktury
#: korygującej, 3 — w dacie innej.
TypKorekty = Literal[1, 2, 3]
TYPY_KOREKTY: tuple[int, ...] = (1, 2, 3)

#: Kody stawek dopuszczone w tym generatorze — podzbiór pełnego
#: wyliczenia `TStawkaPodatku` ze schemy FA(3) (schemat dopuszcza też
#: WDT/eksport/marżę/odwrotne obciążenie — poza zakresem: sprzedaż
#: wyłącznie B2B/B2G krajowa).
STAWKI_DOPUSZCZONE = ("23", "8", "5", "0", "zw")

#: Próg obowiązkowego mechanizmu podzielonej płatności (MPP) — art. 108a
#: ust. 1a ustawy o VAT: "kwota należności ogółem" (czyli wartość BRUTTO
#: całej faktury, nie suma samych pozycji z załącznika nr 15) przekracza
#: tę kwotę. Odesłanie do art. 19 pkt 2 ustawy z 6.03.2018 r. Prawo
#: przedsiębiorców (próg 15 000 zł dla obowiązku bezgotówkowego rozliczenia
#: między przedsiębiorcami). Zweryfikowane wprost w dokumentacji elementu
#: P_18A schemy FA(3) (`schemat_FA(3)_v1-0E.xsd`): "W przypadku faktur, w
#: których kwota należności ogółem przekracza kwotę 15 000 zł [...]
#: obejmujących dokonaną na rzecz podatnika dostawę towarów lub
#: świadczenie usług, o których mowa w załączniku nr 15 do ustawy [...]
#: należy podać wartość '1', w przeciwnym przypadku - wartość '2'".
PROG_MPP_OBOWIAZKOWY_BRUTTO: Decimal = Decimal("15000.00")

_GROSZ = Decimal("0.01")

#: Mapowanie kodu stawki -> (nr grupy P_13_x/P_14_x nagłówka, czy grupa ma P_14).
#: "0" mapuje na P_13_6_1 (0% krajowe, bez WDT/eksportu — jedyny
#: realistyczny wariant dla usług budowlanych krajowych).
#: KOLEJNOŚĆ KLUCZY = kolejność grup w `xsd:sequence` elementu `Fa` schemy
#: `schemat_FA(3)_v1-0E.xsd` (P_13_1, P_13_2, P_13_3, P_13_6_1, P_13_7) —
#: `faktury.fa3.buduj_fa3` emituje grupy w tej kolejności; pilnuje jej
#: `tests/test_faktury_fa3.py`.
_GRUPA_STAWKI: dict[str, tuple[str, bool]] = {
    "23": ("1", True),
    "8": ("2", True),
    "5": ("3", True),
    "0": ("6_1", False),
    "zw": ("7", False),
}


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class PozycjaFaktury:
    nazwa: str
    ilosc: Decimal
    jm: str
    cena_netto: Decimal
    stawka_vat: str  # jedna z STAWKI_DOPUSZCZONE
    #: Czy towar/usługa tej pozycji należy do załącznika nr 15 do ustawy
    # o VAT (roboty budowlane są tam szeroko reprezentowane — 
    #: zadanie). To jest DECYZJA PODATNIKA, nie coś wyliczane
    #: automatycznie po PKWiU/nazwie — program tylko ją zapamiętuje i
    #: egzekwuje konsekwencje (próg MPP, PROG_MPP_OBOWIAZKOWY_BRUTTO).
    zalacznik_15: bool = False
    #: `FaWiersz/StanPrzed` FA(3) — wiersz pokazuje stan PRZED korektą
    #: (faktura korygująca metodą „przed i po", patrz `faktury.fa3`).
    #: Taki wiersz wchodzi do sum ze znakiem minus: sumy faktury
    #: korygującej to różnice (P_13_x/P_14_x/P_15 — art. 106j ust. 2 pkt 5
    #: ustawy o VAT). Dozwolony wyłącznie w `DaneFaktury` z `korekta`.
    stan_przed: bool = False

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

    @property
    def wartosc_netto(self) -> Decimal:
        return _zaokr(self.ilosc * self.cena_netto)

    @property
    def _stawka_procent(self) -> Decimal:
        if self.stawka_vat in ("zw", "0"):
            return Decimal("0")
        return Decimal(self.stawka_vat) / Decimal("100")

    @property
    def kwota_vat(self) -> Decimal:
        return _zaokr(self.wartosc_netto * self._stawka_procent)

    @property
    def wartosc_brutto(self) -> Decimal:
        return self.wartosc_netto + self.kwota_vat


def _czy_mpp_obowiazkowy(pozycje: tuple["PozycjaFaktury", ...], brutto: Decimal) -> bool:
    """Jedyne miejsce liczące regułę obowiązkowego MPP (art. 106e ust. 1
    pkt 18a ustawy o VAT, patrz `PROG_MPP_OBOWIAZKOWY_BRUTTO`) —
    `DaneFaktury.czy_mpp_obowiazkowy` i `podsumuj_pozycje` wołają
    WYŁĄCZNIE tę funkcję („nie duplikuj reguły
    MPP"), żeby próg nie miał dwóch niezależnych implementacji."""
    return any(p.zalacznik_15 for p in pozycje) and brutto > PROG_MPP_OBOWIAZKOWY_BRUTTO


@dataclass(frozen=True)
class Sumy:
    """Podsumowanie pozycji faktury per stawka VAT oraz łącznie —,
, szew „przygotuj / wyślij". Dialog potwierdzenia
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


def podsumuj_pozycje(pozycje: tuple["PozycjaFaktury", ...]) -> Sumy:
    """Sumuje pozycje faktury per stawka VAT oraz łącznie, wraz z P_18A
    słownie —. Przyjmuje SAME pozycje (bez reszty nagłówka
    faktury), bo w kreatorze GUI wywoływana jest PRZED zarezerwowaniem
    numeru przez `faktury.wystaw` (patrz `faktury/wystaw.py`), więc
    pełny `DaneFaktury` jeszcze nie istnieje."""
    if not pozycje:
        raise ValueError("Nie można podsumować pustej listy pozycji faktury.")

    # Wiersz „stan przed korektą" (`stan_przed`) liczy się ze znakiem
    # minus — sumy faktury korygującej są różnicami „po minus przed".
    # Faktura podstawowa takich wierszy nie ma, więc jej sumy są bez zmian.
    def _netto(p: PozycjaFaktury) -> Decimal:
        return -p.wartosc_netto if p.stan_przed else p.wartosc_netto

    def _vat(p: PozycjaFaktury) -> Decimal:
        return -p.kwota_vat if p.stan_przed else p.kwota_vat

    per_stawka: dict[str, tuple[Decimal, Decimal, Decimal]] = {}
    for stawka in {p.stawka_vat for p in pozycje}:
        pozycje_stawki = [p for p in pozycje if p.stawka_vat == stawka]
        suma_netto = sum((_netto(p) for p in pozycje_stawki), Decimal("0.00"))
        suma_vat = sum((_vat(p) for p in pozycje_stawki), Decimal("0.00"))
        per_stawka[stawka] = (suma_netto, suma_vat, suma_netto + suma_vat)

    netto = sum((_netto(p) for p in pozycje), Decimal("0.00"))
    vat = sum((_vat(p) for p in pozycje), Decimal("0.00"))
    brutto = netto + vat

    mpp_obowiazkowy = _czy_mpp_obowiazkowy(pozycje, brutto)
    mpp_obowiazkowy_opis = (
        "obowiązkowy mechanizm podzielonej płatności (MPP)"
        if mpp_obowiazkowy
        else "mechanizm podzielonej płatności nieobowiązkowy"
    )

    return Sumy(
        per_stawka=per_stawka,
        netto=netto,
        vat=vat,
        brutto=brutto,
        mpp_obowiazkowy=mpp_obowiazkowy,
        mpp_obowiazkowy_opis=mpp_obowiazkowy_opis,
    )


@dataclass(frozen=True)
class Podmiot:
    nip: str
    nazwa: str
    adres_l1: str
    adres_l2: str
    kod_kraju: str = "PL"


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

    def __post_init__(self) -> None:
        if not self.przyczyna.strip():
            raise ValueError("Przyczyna korekty nie może być pusta.")
        if self.typ not in TYPY_KOREKTY:
            raise ValueError(f"Nieznany typ korekty {self.typ!r} — dopuszczone: {TYPY_KOREKTY}.")
        if not self.numer_korygowanej.strip() or not self.nr_ksef_korygowanej.strip():
            raise ValueError("Korekta wymaga numeru i numeru KSeF faktury korygowanej.")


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
    # Wchodzi do XML wysyłanego do KSeF od zadania 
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

    def __post_init__(self) -> None:
        if not self.pozycje:
            raise ValueError("Faktura musi mieć co najmniej jedną pozycję.")
        if self.korekta is None and any(p.stan_przed for p in self.pozycje):
            raise ValueError(
                "Wiersz „stan przed korektą” (StanPrzed) jest dozwolony wyłącznie "
                "w fakturze korygującej."
            )
        if self.korekta is not None and not any(p.stan_przed for p in self.pozycje):
            raise ValueError(
                "Faktura korygująca musi mieć co najmniej jeden wiersz stanu przed korektą."
            )
        if self.tryb_vat == "zwolniony_113":
            zle = [p.stawka_vat for p in self.pozycje if p.stawka_vat != "zw"]
            if zle:
                raise ValueError(
                    "Faktura w trybie 'zwolniony_113' (art. 113 ustawy o VAT) — "
                    f"wszystkie pozycje muszą mieć stawkę 'zw', znaleziono: {zle}"
                )
        elif self.tryb_vat == "vat":
            zle = [p.stawka_vat for p in self.pozycje if p.stawka_vat == "zw"]
            if zle:
                raise ValueError(
                    "Faktura w trybie 'vat' nie może mieć pozycji ze stawką 'zw' — "
                    "użyj tryb_vat='zwolniony_113', jeśli sprzedaż jest zwolniona."
                )

    @property
    def _sumy(self) -> Sumy:
        """Deleguje do `podsumuj_pozycje` — JEDYNE miejsce
        liczące sumy i regułę MPP, żeby ścieżka `wystaw`/`fa3` (poniższe
        właściwości) i szew „przygotuj / wyślij" w GUI nie miały dwóch
        niezależnych implementacji tej samej arytmetyki."""
        return podsumuj_pozycje(self.pozycje)

    @property
    def netto(self) -> Decimal:
        return self._sumy.netto

    @property
    def vat(self) -> Decimal:
        return self._sumy.vat

    @property
    def brutto(self) -> Decimal:
        return self._sumy.brutto

    @property
    def czy_mpp_obowiazkowy(self) -> bool:
        """P_18A = "1": jakakolwiek pozycja ma
        `zalacznik_15=True` ORAZ wartość BRUTTO CAŁEJ FAKTURY przekracza
        `PROG_MPP_OBOWIAZKOWY_BRUTTO` — próg dotyczy sumy brutto całej
        faktury ("kwota należności ogółem"), nie samych pozycji z
        załącznika 15 (patrz komentarz źródłowy przy stałej progu)."""
        return self._sumy.mpp_obowiazkowy

    def sumy_per_stawka(self) -> dict[str, tuple[Decimal, Decimal]]:
        """{stawka: (suma_netto, suma_vat)} tylko dla stawek faktycznie
        użytych — potrzebne do wypełnienia grup P_13_x/P_14_x."""
        return {
            stawka: (netto, vat)
            for stawka, (netto, vat, _brutto) in self._sumy.per_stawka.items()
        }

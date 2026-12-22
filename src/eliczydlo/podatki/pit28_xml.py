"""Generator XML zeznania PIT-28(28), wzór 14369 z 14.09.2026 (ryczałt od przychodów ewidencjonowanych).

Dane wchodzą z `uslugi.ryczalt.pit28_roczny`: przychody roku według stawki, roczna połowa składki
zdrowotnej (art. 11 ust. 1a) i miesięczne zaliczki. Moduł wpisuje pozycje, które program wypełnia:
D (przychody według stawki), E.1 (składki społeczne, poz. 98, 100 i 104), E.4 i E.5 (składka zdrowotna),
F.1 (odliczenie składek społecznych na stawki), F.2 (odliczenie składki zdrowotnej na stawki, art. 11 ust. 3),
sumy po odliczeniach, K (podstawa ryczałtu w pełnych złotych), L (ryczałt), N (należny ryczałt,
w pełnych złotych) i rozliczenie zaliczek (poz. 236 do 250, w tym poz. 267 przy wpłatach kwartalnych).
Odliczenia większe od przychodu obcinają się do przychodu, bo zeznanie nie przenosi nadwyżki na następny rok.
Odliczeń z lat poprzednich (poz. 185 do 194), doliczenia (poz. 225) i odliczeń z poz. 229
program nie wypełnia: nie ma ich w danych, a wzorzec je dopuszcza jako puste.
Części B PIT/O (poz. 99: IKZE, internet, darowizny) moduł też nie wypełnia. Gdy są takie wpisy za rok,
`uslugi.ryczalt` odmawia zeznania, zanim tu dojdzie.

Typy pól z XSD: `TKwotaCNieujemna` to pełne złote (podstawa K, należny ryczałt, zaliczki),
pozostałe kwoty są w groszach. Zaliczki miesięczne zaokrąglane są do pełnych złotych przed sumą.

Odmowy (najem punktu 4, spółka, zmienny sposbów wpłat, brak adresu) są w `uslugi.ryczalt`, nie tutaj.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.podatki.pit36_xml import DanePodatnikaP36

NAMESPACE_PIT28 = "http://crd.gov.pl/wzor/2026/09/14/14369/"
_XSD_NS = "http://www.w3.org/2001/XMLSchema"
PLIK_XSD = "PIT-28(28)_v1-1E_schemat.xsd"
#: Wzór 14369 ma `Rok` z `minInclusive` 2026. Za 2027 r. wzoru w programie nie ma (czujka
#: wzorów sprawdza warianty na R+1), więc program odmawia zamiast używać tego schematu.
ROK_WZORU = 2026
KOD_BRAK_WZORU = "ryczalt.pit28_xml_brak_wzoru"
KOD_NIEOBSLUGIWANE = "ryczalt.pit28_xml_nieobslugiwane"
KOD_NIEZGODNE = "ryczalt.pit28_niezgodne_z_schematem"

_GROSZ = Decimal("0.01")
_ZLOTY = Decimal("1")
_ZERO = Decimal("0")
_SETNE = Decimal("0.01")


@dataclass(frozen=True)
class _Stawka:
    """Pozycje wzoru dla jednej stawki: przychód (sekcja D), suma (sekcja z sumami), udział procentowy,
    odliczenie składek społecznych (F.1), odliczenie zdrowotnej (F.2), przychód po odliczeniu, po zwiekszeniach,
    podstawa (K) i ryczałt (L)."""

    procent: Decimal
    przychod: str
    razem: str
    udzial: str
    odliczenie_skladek: str
    odliczenie: str
    po_odliczeniu: str
    po_zwiekszeniach: str
    podstawa: str
    ryczalt: str


#: Pozycje wzoru dla stawek własnych, z numerami z XSD. Przy parach „najem / własne” (8,5 % i 12,5 %)
#: wzór ma najpierw pozycję najmu, potem własną; tu zawsze własną, bo najem jest odmową.
_STAWKI: tuple[_Stawka, ...] = (
    _Stawka(Decimal("3"), "P_26", "P_52", "P_76", "P_109", "P_121", "P_132", "P_173", "P_197", "P_212"),
    _Stawka(Decimal("5.5"), "P_27", "P_53", "P_77", "P_110", "P_122", "P_133", "P_174", "P_198", "P_213"),
    _Stawka(Decimal("8.5"), "P_28", "P_55", "P_79", "P_112", "P_123", "P_135", "P_175", "P_200", "P_215"),
    _Stawka(Decimal("10"), "P_29", "P_56", "P_80", "P_113", "P_124", "P_136", "P_176", "P_201", "P_216"),
    _Stawka(Decimal("12"), "P_30", "P_57", "P_81", "P_114", "P_125", "P_137", "P_177", "P_202", "P_217"),
    _Stawka(Decimal("12.5"), "P_31", "P_59", "P_83", "P_116", "P_126", "P_139", "P_178", "P_204", "P_219"),
    _Stawka(Decimal("14"), "P_32", "P_60", "P_84", "P_117", "P_127", "P_140", "P_179", "P_205", "P_220"),
    _Stawka(Decimal("15"), "P_33", "P_61", "P_85", "P_118", "P_128", "P_141", "P_180", "P_206", "P_221"),
    _Stawka(Decimal("17"), "P_34", "P_62", "P_86", "P_119", "P_129", "P_142", "P_181", "P_207", "P_222"),
)
_KWOTY_MIESIECY: tuple[str, ...] = (
    "P_239", "P_240", "P_241", "P_242", "P_243", "P_244",
    "P_245", "P_246", "P_247", "P_248", "P_249", "P_250",
)
#: Pozycje wpłat kwartalnych: „Miesiąc III / I kwartał” i kolejne, czyli ostatni miesiąc kwartału.
_POZYCJE_KWARTALOW: tuple[str, ...] = ("P_241", "P_244", "P_247", "P_250")
_POZYCJE_STAWEK: frozenset[str] = frozenset(
    nazwa for s in _STAWKI for nazwa in (s.przychod, s.razem, s.udzial, s.odliczenie_skladek, s.odliczenie,
                                         s.po_odliczeniu, s.po_zwiekszeniach, s.podstawa, s.ryczalt)
)


@dataclass(frozen=True)
class DanePit28:
    rok: int
    #: Przychód roku według stawki w procentach (np. 17), przed odliczeniem składki, bez najmu.
    przychody: Mapping[Decimal, Decimal]
    #: Roczne odliczenie połowy składki zdrowotnej (art. 11 ust. 1a), w groszach.
    odliczenie_zdrowotnej: Decimal
    #: Składki na ubezpieczenie społeczne zapłacone w roku za okresy na ryczałcie (art. 11 ust. 1), w groszach.
    skladki_spoleczne: Decimal
    #: Zaliczki WPŁACONE za styczeń do grudnia (sekcja „Wpłacony ryczałt” w XSD), w groszach; P_236 to ich suma.
    #: Wyliczone zaliczki (art. 21 ust. 1) zostają w wydruku, nie w zeznaniu.
    zaliczki: Sequence[Decimal]
    #: Wpłaty kwartalne (art. 21 ust. 1a): zaliczka za kwartał przypada na trzeci miesiąc kwartału.
    kwartalnie: bool


@dataclass(frozen=True)
class Obliczenie:
    #: Wartości pozycji wzoru, już w typie z XSD (pełne złote albo grosze).
    poz: dict[str, Decimal]
    ryczalt_nalezny: Decimal
    zaliczki_wplacone: Decimal
    do_zaplaty: Decimal
    nadplata: Decimal


def _grosze(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _zloty(kwota: Decimal) -> Decimal:
    return kwota.quantize(_ZLOTY, rounding=ROUND_HALF_UP)


def _rozdziel_odliczenie(
    odliczenie: Decimal, przychody: Mapping[_Stawka, Decimal], limity: Mapping[_Stawka, Decimal]
) -> dict[_Stawka, Decimal]:
    """Art. 11 ust. 3: odliczenie proporcjonalnie do przychodów stawek. Każda część w dół do grosza.
    Reszta grosza idzie na stawki z wolnym miejscem w `limity`, zaczynając od największego przychodu,
    więc suma równa się odliczeniu, a żadna stawka nie dostaje więcej niż jej limit."""
    suma = sum(przychody.values(), _ZERO)
    wynik: dict[_Stawka, Decimal] = {s: _ZERO for s in przychody}
    if suma == _ZERO:
        return wynik
    for s, przychod in przychody.items():
        wynik[s] = min((odliczenie * przychod / suma).quantize(_GROSZ, rounding=ROUND_DOWN), limity[s])
    reszta = odliczenie - sum(wynik.values(), _ZERO)
    for s in sorted(przychody, key=lambda s: przychody[s], reverse=True):
        dodatek = min(reszta, limity[s] - wynik[s])
        wynik[s] += dodatek
        reszta -= dodatek
    if reszta != _ZERO:
        raise AssertionError("odliczenie nie mieści się w limitach stawek")
    return wynik


def wylicz(dane: DanePit28) -> Obliczenie:
    """Wartości pozycji wzoru PIT-28 za rok. Czysty rachunek, bez zapisu i bez XML."""
    if dane.rok != ROK_WZORU:
        raise PodatkiError(
            f"Wzór PIT-28(28) obowiązuje za {ROK_WZORU} r., a zlecono rok {dane.rok}. "
            "Brak wzoru dla tego roku, program nie zgaduje struktury.",
            kod=KOD_BRAK_WZORU,
        )
    if len(dane.zaliczki) != 12:
        raise PodatkiError("Zaliczek musi być dwanaście, jedna na miesiąc.", kod=KOD_NIEOBSLUGIWANE)
    stawki = {s.procent: s for s in _STAWKI}
    for procent in dane.przychody:
        if procent not in stawki:
            raise PodatkiError(
                f"Stawka {procent} % nie ma pozycji w PIT-28 dla przychodów własnych.", kod=KOD_NIEOBSLUGIWANE
            )
    przychody = {s: _grosze(dane.przychody.get(s.procent, _ZERO)) for s in _STAWKI}
    if any(p < _ZERO for p in przychody.values()):
        raise PodatkiError(
            "Przychód stawki jest ujemny po korektach. Pozycje wzoru nie przyjmują minusa, "
            "a rozliczenie korekty w PIT-28 nie jest obsługiwane.",
            kod=KOD_NIEOBSLUGIWANE,
        )
    suma = sum(przychody.values(), _ZERO)
    skladki = _grosze(dane.skladki_spoleczne)
    odliczenie = _grosze(dane.odliczenie_zdrowotnej)
    if odliczenie < _ZERO or skladki < _ZERO:
        raise PodatkiError("Odliczenie składek jest ujemne.", kod=KOD_NIEOBSLUGIWANE)
    # Odliczenie większe od przychodu obcina się do przychodu: nadwyżka przepada, bo zeznanie nie ma
    # z czego jej odjąć. Najpierw składki społeczne (poz. 98), potem zdrowotna (poz. 105).
    skladki_w_przychodzie = min(skladki, suma)
    zdrowotna_w_przychodzie = min(odliczenie, suma - skladki_w_przychodzie)
    odliczenia_skladek = _rozdziel_odliczenie(skladki_w_przychodzie, przychody, przychody)
    odliczenia = _rozdziel_odliczenie(
        zdrowotna_w_przychodzie,
        przychody,
        {s: przychody[s] - odliczenia_skladek[s] for s in _STAWKI},
    )

    poz: dict[str, Decimal] = {}
    po_odliczeniu_suma = _ZERO
    ryczalt_suma = _ZERO
    for s in _STAWKI:
        przychod = przychody[s]
        po = przychod - odliczenia_skladek[s] - odliczenia[s]
        podstawa = _zloty(po)
        ryczalt = _grosze(podstawa * s.procent / Decimal("100"))
        poz[s.przychod] = przychod
        poz[s.razem] = przychod
        poz[s.udzial] = (przychod * Decimal("100") / suma).quantize(_SETNE, rounding=ROUND_HALF_UP) if suma else _ZERO
        poz[s.odliczenie_skladek] = odliczenia_skladek[s]
        poz[s.odliczenie] = odliczenia[s]
        poz[s.po_odliczeniu] = po
        poz[s.po_zwiekszeniach] = po
        poz[s.podstawa] = podstawa
        poz[s.ryczalt] = ryczalt
        po_odliczeniu_suma += po
        ryczalt_suma += ryczalt

    poz["P_35"] = suma
    poz["P_63"] = suma
    poz["P_100"] = suma - skladki_w_przychodzie
    if skladki_w_przychodzie > _ZERO:
        poz["P_98"] = skladki_w_przychodzie
        poz["P_104"] = skladki_w_przychodzie
    poz["P_105"] = zdrowotna_w_przychodzie
    poz["P_107"] = zdrowotna_w_przychodzie
    poz["P_144"] = po_odliczeniu_suma
    poz["P_183"] = po_odliczeniu_suma
    poz["P_224"] = ryczalt_suma
    poz["P_228"] = ryczalt_suma
    poz["P_230"] = ryczalt_suma
    nalezny = _zloty(ryczalt_suma)
    poz["P_232"] = nalezny

    miesieczne = [_zloty(z) for z in dane.zaliczki]
    if dane.kwartalnie:
        for numer, poz_kwartalu in enumerate(_POZYCJE_KWARTALOW):
            poz[poz_kwartalu] = sum(miesieczne[3 * numer : 3 * numer + 3], _ZERO)
    else:
        for nazwa, kwota in zip(_KWOTY_MIESIECY, miesieczne, strict=True):
            poz[nazwa] = kwota
    zaplacone = sum(miesieczne, _ZERO)
    poz["P_236"] = zaplacone

    if nalezny > zaplacone:
        do_zaplaty = nalezny - zaplacone
        nadplata = _ZERO
        poz["P_237"] = do_zaplaty
    else:
        do_zaplaty = _ZERO
        nadplata = zaplacone - nalezny
        poz["P_238"] = nadplata
    if dane.kwartalnie:
        poz["P_267"] = Decimal("1")
    return Obliczenie(
        poz=poz,
        ryczalt_nalezny=nalezny,
        zaliczki_wplacone=zaplacone,
        do_zaplaty=do_zaplaty,
        nadplata=nadplata,
    )


def _pozycje_wzoru(sciezka_xsd: Path) -> tuple[tuple[str, str], ...]:
    """Pozycje `PozycjeSzczegolowe` w kolejności XSD (kolejność jest wymagana) z typem pola."""
    drzewo = etree.parse(str(sciezka_xsd))
    (szczegoly,) = drzewo.xpath(
        "//xsd:element[@name='PozycjeSzczegolowe']", namespaces={"xsd": _XSD_NS}
    )
    pozycje: list[tuple[str, str]] = []
    for e in szczegoly.iter(f"{{{_XSD_NS}}}element"):
        nazwa = e.get("name") or ""
        if nazwa.startswith("P_"):
            pozycje.append((nazwa, e.get("type") or ""))
    return tuple(pozycje)


def _tekst(wartosc: Decimal, typ: str) -> str:
    if typ.endswith("TKwotaCNieujemna") or typ.endswith("TKwotaC"):
        if wartosc != _zloty(wartosc):
            raise AssertionError(f"pozycja w pełnych złotych ma grosze: {wartosc}")
        return str(int(wartosc))
    if typ.endswith("TWybor1"):
        return str(int(wartosc))
    return format(wartosc.quantize(_SETNE, rounding=ROUND_HALF_UP), "f")


def buduj_xml(
    obl: Obliczenie,
    podatnik: DanePodatnikaP36,
    *,
    rok: int,
    katalog_xsd: Path,
) -> bytes:
    """XML zeznania PIT-28(28) za `rok`, zwalidowany XSD PRZED zwróceniem. Bez załączników, bo
    dane ryczałtu nie mają wspólników (PIT-28/B) ani PIT/O. Deterministyczny: bez daty wytworzenia."""
    if rok != ROK_WZORU:
        raise PodatkiError(
            f"Wzór PIT-28(28) obowiązuje za {ROK_WZORU} r., a zlecono rok {rok}.",
            kod=KOD_BRAK_WZORU,
        )
    ns = NAMESPACE_PIT28

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{ns}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    root = etree.Element(f"{{{ns}}}Deklaracja", nsmap={None: ns})
    naglowek = el(root, "Naglowek")
    el(
        naglowek,
        "KodFormularza",
        "PIT-28",
        kodSystemowy="PIT-28 (28)",
        kodPodatku="PPE",
        rodzajZobowiazania="Z",
        wersjaSchemy="1-1E",
    )
    el(naglowek, "WariantFormularza", "28")
    el(naglowek, "CelZlozenia", "1", poz="P_6")
    el(naglowek, "Rok", str(rok))
    el(naglowek, "KodUrzedu", podatnik.kod_urzedu)

    podmiot1 = el(root, "Podmiot1", rola="Podatnik")
    osoba = el(podmiot1, "OsobaFizyczna")
    el(osoba, "NIP", podatnik.nip)
    el(osoba, "ImiePierwsze", podatnik.imie)
    el(osoba, "Nazwisko", podatnik.nazwisko)
    el(osoba, "DataUrodzenia", podatnik.data_urodzenia.isoformat(), poz="P_10")
    adres = el(podmiot1, "AdresZamieszkania", rodzajAdresu="RAD")
    a = podatnik.adres
    pol = el(adres, "AdresPol")
    el(pol, "KodKraju", "PL")
    el(pol, "Wojewodztwo", a.wojewodztwo)
    el(pol, "Powiat", a.powiat)
    el(pol, "Gmina", a.gmina)
    if a.ulica:
        el(pol, "Ulica", a.ulica)
    el(pol, "NrDomu", a.nr_domu)
    if a.nr_lokalu:
        el(pol, "NrLokalu", a.nr_lokalu)
    el(pol, "Miejscowosc", a.miejscowosc)
    el(pol, "KodPocztowy", a.kod_pocztowy)

    pozycje = _pozycje_wzoru(katalog_xsd / PLIK_XSD)
    nieznane = set(obl.poz) - {nazwa for nazwa, _ in pozycje}
    if nieznane:
        raise AssertionError(f"pozycje spoza wzoru {PLIK_XSD}: {sorted(nieznane)}")
    szczegoly = el(root, "PozycjeSzczegolowe")
    for nazwa, typ in pozycje:
        if nazwa not in obl.poz:
            continue
        # Stawka bez przychodu nie ma wiersza w zeznaniu: pola wzoru są opcjonalne, a zero
        # w każdej stawce zaśmiecałoby plik. Sumy (np. poz. 35, 63, 144, 224) zostają zawsze.
        if nazwa in _POZYCJE_STAWEK and obl.poz[nazwa] == _ZERO:
            continue
        el(szczegoly, nazwa, _tekst(obl.poz[nazwa], typ))

    # Pouczenia: wzór przyjmuje wyłącznie 1, czyli potwierdzenie zapoznania się z treścią.
    el(root, "Pouczenia", "1")

    xml = etree.tostring(root, encoding="UTF-8")
    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + xml
    wynik = WalidatorXSD(katalog_xsd / PLIK_XSD).waliduj(tresc)
    if not wynik.ok:
        raise PodatkiError(
            f"XML zeznania PIT-28(28) za {rok} nie przechodzi schematu {PLIK_XSD}, plik nie powstał:\n  "
            + "\n  ".join(wynik.bledy[:10]),
            kod=KOD_NIEZGODNE,
        )
    return tresc

"""Rejestr VAT sprzedaży i zakupu.

`rejestr_vat` jest CZYSTYM KONSUMENTEM: czyta
`faktura_sprzedazy`/`pozycja_faktury_sprzedazy` i
`faktura_zakupu`, zapisuje wyłącznie do WŁASNYCH tabel
(`rejestr_vat_sprzedaz`, `rejestr_vat_zakup`, migracja 0005). Nigdy nie
pisze do `kpir_wpis` — kierunek zależności.

Klasyfikacje, których program NIE wyprowadza automatycznie z treści
faktury (GTU, TP, prawo do odliczenia) są DECYZJĄ KSIĘGOWĄ przekazywaną
jawnie przez wołającego — dokładnie ten sam wzorzec co `zalacznik_15`
i `kolumna_kosztu` (`kpir.model`)."""

from __future__ import annotations

from eliczydlo.bledy import VatJpkError
import sqlite3
from collections.abc import Iterable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import przelicz_na_pln
from eliczydlo.kpir.model import NAZWA_SPRZEDAWCY_TESTOWEGO
from eliczydlo.podatki.momenty import data_obowiazku_vat, dzien_w_polsce, okres_miesieczny

TypDokumentuSprzedazy = Literal["RO", "WEW", "FP"]
DokumentZakupu = Literal["MK", "VAT_RR", "WEW"]
PrawoDoOdliczenia = Literal["pelne", "czesciowe", "brak"]

_GROSZ = Decimal("0.01")

#: Mapowanie kodu stawki VAT (jak w `faktury.model.STAWKI_DOPUSZCZONE`) na
#: parę kolumn (K_podstawa, K_podatek) rejestru sprzedaży — wprost wg
#: `SprzedazWiersz` w `JPK_V7M(3)_schemat.xsd`. Stawka "0" i "zw" mają
#: tylko kolumnę podstawy (podatek zawsze 0, schema nie przewiduje dla
#: nich osobnego pola podatku).
#: Stawki zagraniczne (migracja 0065): "np II" (usługi z art. 100 ust. 1 pkt 4)
#: wpisuje się w K_11 i w K_12 jednocześnie. Że K_12 jest pozycją „w tym” względem
#: K_11, to wniosek z sumy P_37 (XSD nie mówi tego wprost), do potwierdzenia
#: objaśnieniami MF do JPK_V7M(3).
_KOLUMNY_STAWKI: dict[str, tuple[tuple[str, ...], str | None]] = {
    "23": (("k_19",), "k_20"),
    "8": (("k_17",), "k_18"),
    "5": (("k_15",), "k_16"),
    "0": (("k_13",), None),
    "zw": (("k_10",), None),
    "0 WDT": (("k_21",), None),
    "0 EX": (("k_22",), None),
    "np I": (("k_11",), None),
    "np II": (("k_11", "k_12"), None),
}

# Kody GTU z ust. 3 rozporządzenia MF z 15.10.2019 (JPK_V7M, pola
#: GTU_01–GTU_13) ze skróconym opisem dla kreatora faktury.
OPISY_GTU: dict[str, str] = {
    "01": "napoje alkoholowe",
    "02": "paliwa (art. 103 ust. 5aa)",
    "03": "oleje opałowe i smarowe",
    "04": "wyroby tytoniowe, susz, płyn do e-papierosów",
    "05": "odpady",
    "06": "urządzenia elektroniczne, części i materiały",
    "07": "pojazdy i części samochodowe",
    "08": "metale szlachetne i nieszlachetne",
    "09": "leki i wyroby medyczne",
    "10": "dostawa budynków, budowli i gruntów",
    "11": "przenoszenie uprawnień do emisji gazów cieplarnianych",
    "12": "usługi niematerialne: doradcze, prawne, zarządcze, marketingowe i podobne",
    "13": "usługi transportowe i gospodarki magazynowej",
}
KODY_GTU = tuple(OPISY_GTU)

_GTU_POLA = tuple(f"gtu_{kod}" for kod in KODY_GTU)


def kody_gtu(kody: str | Iterable[str]) -> frozenset[str]:
    """Kody GTU z napisu `"01,12"` albo z listy napisów -> `frozenset`
    dwucyfrowych kodów (`"1"` -> `"01"`). Nieznany kod to `ValueError`.

    Wołający sprawdza kody PRZED wystawieniem faktury: `zasilanie_sprzedaz`
    biegnie dopiero po wysyłce do KSeF, więc odmowa tam zostawiłaby fakturę
    w rejestrze krajowym bez wiersza w rejestrze VAT."""
    czesci = kody.split(",") if isinstance(kody, str) else kody
    wynik = frozenset(c.strip().zfill(2) for c in czesci if c.strip())
    nieznane = sorted(wynik - set(KODY_GTU))
    if nieznane:
        raise ValueError(
            f"Nieznane kody GTU: {', '.join(nieznane)} — dopuszczone: {', '.join(KODY_GTU)}."
        )
    return wynik


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def zasilanie_sprzedaz(
    conn: sqlite3.Connection,
    faktura_sprzedazy_id: int,
    *,
    gtu: frozenset[str] = frozenset(),
    tp: bool = False,
    typ_dokumentu: TypDokumentuSprzedazy | None = None,
) -> int:
    """Zasila `rejestr_vat_sprzedaz` z jednej faktury sprzedaży.

    Rozbicie kwot per stawkę VAT liczone z `pozycja_faktury_sprzedazy`
    (nie z samego zagregowanego `netto`/`vat` faktury — faktura
    wielostawkowa musi trafić do właściwych kolumn K_xx osobno).

    `gtu`: zbiór kodów GTU faktycznie dotyczących tej faktury (np.
    `frozenset({"10"})` przy sprzedaży gruntu/budynku — usługa budowlana
    jako USŁUGA zwykle nie ma żadnego GTU, GTU_10 dotyczy DOSTAWY
    budynków/budowli/gruntów, nie usługi budowlanej, patrz README modułu).

    Idempotentne: ponowne wywołanie dla tej samej faktury zwraca id już
    istniejącego wiersza, nie tworzy duplikatu (UNIQUE na
    faktura_sprzedazy_id — analogicznie do idempotencji `ksef pull`).

    Sprawdzenie idempotencji, odczyt faktury z pozycjami i zapis wiersza
    są w JEDNEJ transakcji. Sprawdzenie przed `BEGIN IMMEDIATE` niczego
    nie gwarantowało: dwóch równoległych pisarzy mogło je przejść
    jednocześnie i o duplikat rozbiłby się dopiero UNIQUE."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        istniejacy = conn.execute(
            "SELECT id FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
            (faktura_sprzedazy_id,),
        ).fetchone()
        if istniejacy is not None:
            return istniejacy["id"]

        faktura = conn.execute(
            "SELECT * FROM faktura_sprzedazy WHERE id = ?", (faktura_sprzedazy_id,)
        ).fetchone()
        if faktura is None:
            raise VatJpkError(f"Brak faktury sprzedaży id={faktura_sprzedazy_id}", kod="rejestr_vat.faktura_nieznana")
        if faktura["status"] not in ("przyjeta", "wyslana", "offline"):
            raise VatJpkError(
                f"Faktura {faktura['numer']} ma status {faktura['status']!r} — "
                "rejestr VAT przyjmuje tylko faktury faktycznie wystawione "
                "(przyjeta/wyslana/offline), nie robocze ani odrzucone.", kod="rejestr_vat.faktura_nieprzyjeta"
            )

        pozycje = conn.execute(
            "SELECT stawka_vat, wartosc_netto, kwota_vat, stan_przed "
            "FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? ORDER BY lp",
            (faktura_sprzedazy_id,),
        ).fetchall()

        # Faktura korygująca (seria FK, migracja 0041) ma wiersze „przed" i
        # „po" — do rejestru idzie RÓŻNICA, czyli wiersz `stan_przed` ze
        # znakiem minus. Tak samo liczy P_13_x/P_14_x w XML
        # (`faktury.model.podsumuj_pozycje`), więc rejestr i dokument w KSeF
        # nie mogą się rozjechać. Faktura podstawowa nie ma takich wierszy.
        sumy: dict[str, tuple[Decimal, Decimal]] = {}
        # Korekta zaliczki (KOR_ZAL, seria FK) też niesie zaliczkę w nagłówku: różnicę netto i VAT.
        # Jej pozycje (zamówienie przed i po) dawałyby zero, więc bierze się nagłówek.
        korygowana_zal = faktura["seria"] == "FK" and conn.execute(
            "SELECT seria FROM faktura_sprzedazy WHERE id = ?", (faktura["koryguje_fakture_id"],)
        ).fetchone()[0] == "ZAL"
        if faktura["seria"] == "ZAL" or korygowana_zal:
            # Faktura zaliczkowa: do rejestru idzie KWOTA ZALICZKI z nagłówka
            # (netto = Z_B minus K_P, vat = K_P), nie suma pozycji zamówienia.
            # Wszystkie pozycje mają stawkę zaliczki (`faktury.model.DaneFaktury`),
            # więc stawka jest jedna.
            stawki = {p["stawka_vat"] for p in pozycje}
            if len(stawki) != 1:
                raise VatJpkError(
                    f"Faktura zaliczkowa {faktura['numer']} ma pozycje z kilkoma stawkami "
                    f"({sorted(stawki)}) — rejestr VAT nie wie, którą stawkę zaliczki zapisać.",
                    kod="rejestr_vat.zaliczka_stawki",
                )
            sumy[stawki.pop()] = (_dec(faktura["netto"]), _dec(faktura["vat"]))
        else:
            for p in pozycje:
                znak = Decimal("-1") if p["stan_przed"] else Decimal("1")
                netto, vat = sumy.get(p["stawka_vat"], (Decimal("0"), Decimal("0")))
                sumy[p["stawka_vat"]] = (
                    netto + znak * _dec(p["wartosc_netto"]),
                    vat + znak * _dec(p["kwota_vat"]),
                )

        if faktura["seria"] == "ROZ":
            # Faktura rozliczeniowa: pozycje to PEŁNE zamówienie, a do rejestru idzie
            # reszta po odjęciu zaliczek, per stawka (art. 106f ust. 3 ustawy o VAT).
            # Każda rozliczona zaliczka ma jedną stawkę (pozycje zamówienia tej
            # samej stawki), więc jej netto i VAT odejmuję od tej stawki.
            zaliczki = conn.execute(
                "SELECT z.id, z.numer, z.netto, z.vat FROM rozliczenie_zaliczki AS rz "
                "JOIN faktura_sprzedazy AS z ON z.id = rz.zaliczka_id "
                "WHERE rz.rozliczenie_id = ?",
                (faktura_sprzedazy_id,),
            ).fetchall()
            for zal in zaliczki:
                stawki_zal = {
                    p["stawka_vat"]
                    for p in conn.execute(
                        "SELECT stawka_vat FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?",
                        (zal["id"],),
                    ).fetchall()
                }
                if len(stawki_zal) != 1:
                    raise VatJpkError(
                        f"Zaliczka {zal['numer']} ma pozycje z kilkoma stawkami ({sorted(stawki_zal)}), "
                        "więc rozliczenie nie wie, którą stawkę pomniejszyć.",
                        kod="rejestr_vat.zaliczka_stawki",
                    )
                stawka = stawki_zal.pop()
                netto, vat = sumy.get(stawka, (Decimal("0"), Decimal("0")))
                sumy[stawka] = (netto - _dec(zal["netto"]), vat - _dec(zal["vat"]))

        # Faktura w walucie obcej: podstawa i VAT w złotych po kursie VAT z faktury,
        # tym samym wzorem co `faktury.model.DaneFaktury.netto_pln_per_stawka` i
        # `vat_pln_per_stawka` (art. 106e ust. 11 ustawy o VAT).
        kurs = None if faktura["kurs_nbp"] is None else _dec(faktura["kurs_nbp"])
        wartosci_kolumn_dec: dict[str, Decimal] = {}
        for stawka, (netto, vat) in sumy.items():
            kol_podstawy, kol_podatek = _KOLUMNY_STAWKI[stawka]
            podstawa = _zaokr(netto) if kurs is None else przelicz_na_pln(netto, kurs)
            for kol_podstawa in kol_podstawy:
                wartosci_kolumn_dec[kol_podstawa] = (
                    wartosci_kolumn_dec.get(kol_podstawa, Decimal("0")) + podstawa
                )
            if kol_podatek is not None:
                wartosci_kolumn_dec[kol_podatek] = (
                    _zaokr(vat) if kurs is None else przelicz_na_pln(vat, kurs)
                )
        wartosci_kolumn: dict[str, str] = {
            kol: str(wartosc) for kol, wartosc in wartosci_kolumn_dec.items()
        }

        # Okres deklaracji wyznacza MOMENT POWSTANIA OBOWIĄZKU
        # PODATKOWEGO, a ten przy usługach budowlanych na rzecz
        # podatnika zależy od daty wystawienia, nie od daty sprzedaży
        # (art. 19a ust. 5 pkt 3 lit. a ustawy o VAT). Do brany
        # był zawsze dzień sprzedaży — przy przełomie miesiąca faktura
        # trafiała do JPK_V7M o miesiąc za wcześnie.
        if faktura["data_wystawienia"] is None:
            raise VatJpkError(
                f"Faktura {faktura['numer']} (id={faktura_sprzedazy_id}) nie ma "
                "daty wystawienia, a z niej liczy się okres obowiązku "
                "podatkowego. Uzupełnij datę wystawienia, potem powtórz "
                "zasilenie rejestru VAT.", kod="rejestr_vat.bez_daty_wystawienia"
            )

        data_wykonania = date.fromisoformat(
            faktura["data_sprzedazy"] or faktura["data_wystawienia"]
        )
        data_wystawienia = date.fromisoformat(faktura["data_wystawienia"])
        # WDT (stawka 0 WDT) ma obowiązek z art. 20 ust. 1: okres to miesiąc wystawienia
        # albo 15. dzień następnego miesiąca, a nie miesiąc dostawy.
        wdt = any(p["stawka_vat"] == "0 WDT" for p in pozycje)
        okres = okres_miesieczny(
            data_obowiazku_vat(
                data_wykonania,
                data_wystawienia,
                usluga_budowlana=bool(faktura["usluga_budowlana"]),
                wewnatrzwspolnotowa_dostawa=wdt,
            )
        )
        if faktura["seria"] == "FK":
            okres, gtu, tp = _okres_i_oznaczenia_korekty(conn, faktura, gtu=gtu, tp=tp)
        gtu_wybrane = {f"gtu_{kod}" for kod in kody_gtu(gtu)}
        gtu_wartosci = {pole: (1 if pole in gtu_wybrane else 0) for pole in _GTU_POLA}

        kolumny = [
            "okres", "faktura_sprzedazy_id", "nr_kontrahenta", "nazwa_kontrahenta",
            "dowod_sprzedazy", "data_wystawienia", "data_sprzedazy", "nr_ksef", "off",
            "typ_dokumentu", "tp",
            *_GTU_POLA,
            *wartosci_kolumn.keys(),
        ]
        wartosci: list[object] = [
            okres,
            faktura_sprzedazy_id,
            faktura["nabywca_nip"],
            faktura["nabywca_nazwa"],
            faktura["numer"],
            faktura["data_wystawienia"],
            faktura["data_sprzedazy"],
            faktura["nr_ksef"],
            1 if faktura["status"] == "offline" else 0,
            typ_dokumentu,
            1 if tp else 0,
            *[gtu_wartosci[pole] for pole in _GTU_POLA],
            *wartosci_kolumn.values(),
        ]
        znaki_zapytania = ", ".join("?" for _ in wartosci)
        cur = conn.execute(
            f"INSERT INTO rejestr_vat_sprzedaz ({', '.join(kolumny)}) VALUES ({znaki_zapytania})",
            wartosci,
        )
        from eliczydlo.core.db import wymagany_lastrowid

        nowy_id = wymagany_lastrowid(cur)
    return nowy_id


def _okres_i_oznaczenia_korekty(
    conn: sqlite3.Connection,
    faktura: sqlite3.Row,
    *,
    gtu: frozenset[str],
    tp: bool,
) -> tuple[str, frozenset[str], bool]:
    """Okres i oznaczenia GTU/TP wiersza rejestru faktury KORYGUJĄCEJ.

    Okres wyznacza `TypKorekty` z XML (kopia w `faktura_sprzedazy
    .typ_korekty`, migracja 0041):
    * 1 — skutek w dacie ujęcia faktury pierwotnej: okres wiersza rejestru
      faktury korygowanej (ten, w którym ją wykazano, nie przeliczany);
    * 2 — skutek w dacie wystawienia korekty: miesiąc daty wystawienia;
    * 3 — w dacie innej: odmowa, bo tej daty FA(3) nie niesie, a program
      jej nie zgaduje (reguła 5).

    GTU i TP przechodzą z wiersza rejestru faktury korygowanej — korekta
    dotyczy tej samej transakcji. Wołający, który podał wartości domyślne
    (brak GTU, `tp=False`), dostaje oznaczenia faktury korygowanej; podane
    jawnie i różne od nich to sprzeczność, nie wybór — odmowa."""
    korygowana = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (faktura["koryguje_fakture_id"],),
    ).fetchone()
    if korygowana is None:
        raise VatJpkError(
            f"Faktura korygująca {faktura['numer']} wskazuje fakturę "
            f"id={faktura['koryguje_fakture_id']}, która nie ma wiersza w rejestrze "
            "VAT sprzedaży — nie ma z czego wziąć okresu ani oznaczeń GTU/TP.", kod="rejestr_vat.korekta_bez_podstawy"
        )
    gtu_korygowanej = frozenset(
        pole[-2:] for pole in _GTU_POLA if korygowana[pole] == 1
    )
    tp_korygowanej = bool(korygowana["tp"])
    podane = kody_gtu(gtu)
    if (podane or tp) and (podane != gtu_korygowanej or tp != tp_korygowanej):
        raise VatJpkError(
            f"Oznaczenia podane dla korekty {faktura['numer']} (GTU {sorted(podane)}, "
            f"TP={tp}) różnią się od oznaczeń faktury korygowanej "
            f"{korygowana['dowod_sprzedazy']} (GTU {sorted(gtu_korygowanej)}, "
            f"TP={tp_korygowanej}). Korekta przejmuje je z faktury korygowanej.", kod="rejestr_vat.korekta_bez_podstawy"
        )

    typ = faktura["typ_korekty"]
    if typ == 1:
        okres = str(korygowana["okres"])
    elif typ == 2:
        okres = okres_miesieczny(date.fromisoformat(faktura["data_wystawienia"]))
    else:
        raise VatJpkError(
            f"Faktura korygująca {faktura['numer']} ma TypKorekty={typ}. Rejestr VAT "
            "obsługuje 1 (okres faktury pierwotnej) i 2 (okres wystawienia korekty); "
            "dla 3 („data inna”) FA(3) nie niesie daty, a program jej nie zgaduje.", kod="rejestr_vat.korekta_bez_podstawy"
        )
    return okres, gtu_korygowanej, tp_korygowanej


def _waliduj_odliczenie(prawo_do_odliczenia: PrawoDoOdliczenia, proporcja: Decimal | None) -> None:
    if prawo_do_odliczenia == "czesciowe":
        if proporcja is None or not (Decimal("0") < proporcja < Decimal("1")):
            raise ValueError(
                "prawo_do_odliczenia='czesciowe' wymaga 'proporcja' w przedziale "
                "(0, 1) — dla 0 użyj 'brak', dla 1 użyj 'pelne'."
            )
    elif proporcja is not None:
        raise ValueError(
            "'proporcja' ma sens wyłącznie z prawo_do_odliczenia='czesciowe'."
        )


def vat_nieodliczony(
    vat: Decimal, prawo_do_odliczenia: PrawoDoOdliczenia, proporcja: Decimal | None = None
) -> Decimal:
    """Kwota VAT z faktury, której program NIE odlicza: cała przy `'brak'`,
    reszta po proporcji przy `'czesciowe'`, zero przy `'pelne'`.

    To ta sama zaokrąglona kwota, którą `zasilanie_zakup` zostawia poza K_41/
    K_43. Art. 22g ust. 3 ustawy o PIT wlicza ją do wartości początkowej
    środka trwałego, a art. 22d ust. 1 porównuje wartość początkową z progiem.
    """
    _waliduj_odliczenie(prawo_do_odliczenia, proporcja)
    kwota = _zaokr(_dec(vat))
    if prawo_do_odliczenia == "pelne":
        return Decimal("0")
    if prawo_do_odliczenia == "brak":
        return kwota
    assert proporcja is not None
    return kwota - _zaokr(kwota * proporcja)


def zasilanie_zakup(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    prawo_do_odliczenia: PrawoDoOdliczenia = "pelne",
    proporcja: Decimal | None = None,
    srodek_trwaly: bool = False,
    dokument_zakupu: DokumentZakupu | None = None,
    imp: bool = False,
) -> int | None:
    """Zasila `rejestr_vat_zakup` z jednej faktury zakupu.

    `prawo_do_odliczenia`:
    - `'pelne'` — cała kwota VAT trafia do K_41 (środek trwały) albo
      K_43 (pozostałe towary/usługi), netto bez zmian do K_40/K_42.
    - `'czesciowe'` — `proporcja` (Decimal, 0 < p < 1: prewspółczynnik
      art. 86 ust. 2a albo współczynnik art. 90 ustawy o VAT) mnoży
      wyłącznie kwotę VAT do odliczenia (K_41/K_43); netto do K_40/K_42
      wykazywane w PEŁNEJ wysokości (tak liczy to schema — K_40/K_42 to
      wartość netto zakupu, nie "netto do odliczenia").
    - `'brak'` — K_40..K_43 pozostają puste. Faktura zostaje w tym
      rejestrze (audyt), ale generator JPK (`jpk.v7m`) pomija taki wiersz
      w ewidencji zakupu — bez prawa do odliczenia nie ma podstawy do
      wykazania żadnej kwoty K_40-K_43.

    Zwraca `None` (bez zapisu), jeśli sprzedawcą jest
    `NAZWA_SPRZEDAWCY_TESTOWEGO` (syntetyczna faktura testowa z
    api-test.ksef.mf.gov.pl — analogicznie do `kpir.model.zaksieguj_fakture_zakupu`).

    Idempotentne: ponowne wywołanie dla tej samej faktury zwraca id już
    istniejącego wiersza.

    Walidacja argumentów (`prawo_do_odliczenia`/`proporcja`) zostaje PRZED
    transakcją — jej wynik nie zależy od stanu bazy, więc nie ma po co
    trzymać blokady pisarza na czas jej wykonania. Wszystko, co bazy
    dotyka — sprawdzenie idempotencji, odczyt faktury i zapis — jest w
    jednej transakcji."""
    _waliduj_odliczenie(prawo_do_odliczenia, proporcja)

    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        istniejacy = conn.execute(
            "SELECT id FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        if istniejacy is not None:
            return istniejacy["id"]

        faktura = conn.execute(
            "SELECT * FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if faktura is None:
            raise VatJpkError(f"Brak faktury zakupu id={faktura_zakupu_id}", kod="rejestr_vat.faktura_nieznana")
        if faktura["sprzedawca_nazwa"] == NAZWA_SPRZEDAWCY_TESTOWEGO:
            return None

        # faktura_zakupu.netto/vat to TEXT (Decimal) od migracji 0009 — do
        # wcześniej były REAL, co przeciekałoby jako "1000.0" zamiast "1000.00"
        # do kolumn K_xx tego modułu. Zaokrąglenie do grosza zostaje jako
        # zabezpieczenie granicy modułu, nie jako obejście typu kolumny.
        netto = _zaokr(_dec(faktura["netto"]))
        vat = _zaokr(_dec(faktura["vat"]))

        k_netto: Decimal | None
        k_vat: Decimal | None
        if prawo_do_odliczenia == "brak":
            k_netto = None
            k_vat = None
        elif prawo_do_odliczenia == "pelne":
            k_netto = netto
            k_vat = vat
        else:  # 'czesciowe'
            assert proporcja is not None
            k_netto = netto
            k_vat = _zaokr(vat * proporcja)

        kol_netto, kol_vat = ("k_40", "k_41") if srodek_trwaly else ("k_42", "k_43")

        # data_przyjecia_ksef = moment, w którym faktura trafiła do skrzynki
        # nabywcy w KSeF — funkcjonalny odpowiednik "daty otrzymania dowodu"
        # (DataWplywu w schemie), od której liczy się okres, w którym powstaje
        # prawo do odliczenia (art. 86 ust. 10b pkt 1 ustawy o VAT). KSeF
        # zapisuje chwilę w UTC; rejestr i `DataWplywu` w JPK to dzień w Polsce.
        dzien_wplywu = dzien_w_polsce(faktura["data_przyjecia_ksef"])
        okres = okres_miesieczny(dzien_wplywu)

        cur = conn.execute(
            f"""
            INSERT INTO rejestr_vat_zakup (
                okres, faktura_zakupu_id, nr_dostawcy, nazwa_dostawcy, dowod_zakupu,
                data_zakupu, data_wplywu, nr_ksef, off, dokument_zakupu, imp,
                prawo_do_odliczenia, proporcja_odliczenia, srodek_trwaly,
                {kol_netto}, {kol_vat}
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres,
                faktura_zakupu_id,
                faktura["sprzedawca_nip"],
                faktura["sprzedawca_nazwa"] or faktura["sprzedawca_nip"] or "nieznany",
                faktura["numer_faktury"],
                faktura["data_wystawienia"],
                dzien_wplywu.isoformat(),
                faktura["nr_ksef"],
                0,
                dokument_zakupu,
                1 if imp else 0,
                prawo_do_odliczenia,
                str(proporcja) if proporcja is not None else None,
                1 if srodek_trwaly else 0,
                str(k_netto) if k_netto is not None else None,
                str(k_vat) if k_vat is not None else None,
            ),
        )
        from eliczydlo.core.db import wymagany_lastrowid

        nowy_id = wymagany_lastrowid(cur)
    return nowy_id

"""Formularz kreatora faktury sprzedaży: pola z żądania -> napisy dla
adaptera (`polecenia.podsumuj_fakture_z_formularza`, `wystaw_fakture_z_formularza`).

Strona niczego tu nie parsuje do liczb ani dat: pola idą do adaptera jako
napisy (z formularza albo z kolejki), a jedyne miejsce, które zamienia je w
dane faktury, to `klienci.formularze_faktury` (reguła 19). Ten moduł tylko
układa żądanie w słowniki tak samo przy każdym kroku kreatora (formularz,
podsumowanie, wysłanie), żeby trzy trasy nie miały trzech kopii.

Wiersze pozycji przychodzą jako równoległe listy pól `poz_*`; listy o różnej
długości to zepsute żądanie (400), nie zgadywanie, który wiersz do którego.
Znaczniki „załącznik 15” i „usługa budowlana” są jawnym wyborem „tak/nie”
(nigdy domyślnym zaznaczeniem po stronie serwera: brak pola = „nie” tylko
dlatego, że formularz zawsze wysyła oba pola).

Formularz kreatora rysuje stawkę VAT i „Zał. 15” jako przełączniki
(przyciski radio), a radio różnych wierszy nie mogą dzielić nazwy. Dlatego
wiersz niesie ukryte `poz_id`, a jego przełączniki mają nazwy `stawka_<id>`
i `zal15_<id>`; ta zależność składa z nich listy `poz_stawka_vat` i
`poz_zalacznik_15` w kolejności wierszy. Żądanie bez `poz_id` (kroki 2 i 3
kreatora, które przenoszą pola ukryte) niesie listy wprost, jak dawniej.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from fastapi import Form, HTTPException, Request

from eliczydlo.klienci import polecenia
from eliczydlo.faktury.model import KLUCZE_STAWEK_VAT, STAWKI_RAPORTU_KASY, etykieta_stawki_raportu_kasy
from eliczydlo.kpir.srodki_trwale import KATEGORIE_SAMOCHODU
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.cit import KLUCZE_LIMITU_CIT
from eliczydlo.rejestr_vat.model import kody_gtu

#: Pola nagłówka wysyłane jako napisy; kolejność jak w oknie (kontrahent,
#: potem dane faktury).
POLA_NAGLOWKA = (
    "nabywca_nazwa",
    "nabywca_adres_l1",
    "nabywca_adres_l2",
    "miejsce_wystawienia",
    "data_wystawienia",
    "data_sprzedazy",
    "tryb_vat",
    "sprzedawca_adres_l1",
    "sprzedawca_adres_l2",
)
TRYBY_VAT = ("zwolniony_113", "vat")
TAK_NIE = ("tak", "nie")

#: Polskie etykiety trybów VAT i stawek dla przełączników (klucze zostają
#: w żądaniu; użytkownik ich nie widzi).
ETYKIETY_TRYBOW = {
    "zwolniony_113": "Zwolnienie podmiotowe (art. 113)",
    "vat": "Czynny podatnik VAT",
}
#: Stawki, których procent idzie z rejestru reguł na dzień (`faktury.model.procent_stawki`).
STAWKI_Z_REJESTRU = ("23", "8", "5")
#: Etykiety stawek bez procentu przepisu: zerowa i zwolnienia to nazwy stawek, nie liczby z ustawy.
ETYKIETY_STAWEK_BEZ_REJESTRU = {
    "0": "0%",
    "zw": "zw.",
    "0 WDT": "0% WDT",
    "0 EX": "0% eksport",
    "np I": "np I",
    "np II": "np II",
}


#: Opisy kategorii samochodu osobowego do listy wyboru (art. 16 ust. 1 pkt 4 CIT, art. 23 ust. 1 pkt 4 PIT).
OPISY_KATEGORII_SAMOCHODU = {
    "a": "także pojazd elektryczny i wodorowy",
    "b": "emisja CO2 poniżej 50 g/km",
    "c": "emisja CO2 od 50 g/km",
}


def limity_samochodu_wybor(
    na_dzien: date, ksiegi_handlowe: bool, dopisek_przed_2026: bool
) -> list[tuple[str, str]]:
    """Kategorie samochodu z limitem z rejestru na dzień, jako pary (kategoria, etykieta).
    Spółka liczy według limitu CIT, JDG według PIT: te same mapy kategorii co w domenie.
    `dopisek_przed_2026` dokleja lit. c z limitem dla samochodu wprowadzonego do ewidencji przed 1.01.2026.
    Tylko ekran środków trwałych wybiera samochód z ewidencji. Leasing i najem (pkt 47a) liczą lit. c
    zawsze z limitem 100 000 zł, więc dopisek w ich formularzu obiecywałby co innego niż liczy program."""
    klucze = KLUCZE_LIMITU_CIT if ksiegi_handlowe else KATEGORIE_SAMOCHODU
    wybor: list[tuple[str, str]] = []
    for kategoria, klucz in klucze.items():
        etykieta = f"{kategoria}: {rejestr_regul.liczba_tekst(klucz, na_dzien)} zł ({OPISY_KATEGORII_SAMOCHODU[kategoria]})"
        if kategoria == "c" and dopisek_przed_2026:
            klucz_przed_2026 = (
                rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_C_PRZED_2026
                if ksiegi_handlowe
                else rejestr_regul.SAMOCHOD_LIMIT_KAT_C_PRZED_2026
            )
            etykieta += f"; wprowadzony przed 1.01.2026: {rejestr_regul.liczba_tekst(klucz_przed_2026, na_dzien)} zł"
        wybor.append((kategoria, etykieta))
    return wybor


def stawki_vat_do_wyboru(na_dzien: date) -> list[dict[str, str]]:
    """Stawki 23, 8 i 5 do list wyboru na szablonach: `procent` to napis z rejestru na dzień (`23`),
    bez znaku `%`, bo szablon go dopisuje."""
    return [{"wartosc": s, "procent": rejestr_regul.procent_tekst(KLUCZE_STAWEK_VAT[s], na_dzien)} for s in STAWKI_Z_REJESTRU]


def stawki_raportu_kasy_do_wyboru(na_dzien: date) -> list[dict[str, str]]:
    """Stawki raportu kasy (`STAWKI_RAPORTU_KASY`) do listy wyboru na szablonie: 23, 8 i 5 % z rejestru na dzień,
    0 %, a zw bez znaku %. Osobna lista, bo zw i 0 % nie wchodzą do `stawki_vat_do_wyboru` faktury."""
    return [
        {"wartosc": s, "etykieta": etykieta_stawki_raportu_kasy(s, na_dzien)} for s in STAWKI_RAPORTU_KASY
    ]


def etykieta_stawki(stawka: str, na_dzien: date) -> str:
    """Napis stawki do przełącznika: 23, 8 i 5 z rejestru na dzień (`23%`), reszta bez zmian."""
    if stawka in STAWKI_Z_REJESTRU:
        return f"{rejestr_regul.procent_tekst(KLUCZE_STAWEK_VAT[stawka], na_dzien)}%"
    return ETYKIETY_STAWEK_BEZ_REJESTRU.get(stawka, stawka)
#: Rodzaj identyfikatora nabywcy (`Podmiot.rodzaj_id` w domenie). Etykiety dla przełącznika.
ETYKIETY_RODZAJOW_ID = {
    "nip": "NIP krajowy",
    "vat_ue": "Numer VAT UE (nabywca z UE)",
    "nr_id": "Identyfikator podatkowy spoza UE",
    "brak_id": "Bez NIP (krajowy nabywca bez identyfikatora)",
}
#: Rodzaj sprzedaży OSS pozycji (art. 130a-130d ustawy o VAT). Pusty wybór to pozycja bez oznaczenia OSS:
#: domena odmawia, gdy nabywca jest konsumentem z UE, a w pozostałych przypadkach pozycja idzie jak zwykle.
ETYKIETY_RODZAJOW_OSS = {
    "": "wybierz rodzaj",
    "wsto": "WSTO (wysyłka towarów)",
    "tbe": "TBE (usługi telekomunikacyjne, nadawcze i elektroniczne)",
    "poza_oss": "poza OSS (rozliczenie w Polsce)",
    "ioss": "IOSS (przesyłka do 150 euro, procedura importu)",
    "ioss_akcyza": "IOSS: wyrób akcyzowy (odmowa, poza procedurą)",
}


@dataclass(frozen=True)
class FormularzFaktury:
    rok: str
    nabywca_nip: str
    termin: str
    #: Słownik w formacie adaptera (`wystaw_fakture_z_formularza(pola=...)`).
    pola: dict[str, Any]
    #: Lista w formacie adaptera (`pozycje=...`).
    pozycje: list[dict[str, Any]]
    #: Znacznik TP (art. 32 ust. 2 pkt 1 ustawy o VAT) i kody GTU — decyzje
    #: księgowe dla rejestru VAT, nie pola faktury, więc poza `pola`.
    tp: bool = False
    #: Zbycie własnego środka trwałego albo wyposażenia w zawieszeniu (art. 25 ust. 2 pkt 3): jawna flaga.
    zbycie_srodka_trwalego: bool = False
    gtu: tuple[str, ...] = ()
    #: `online` albo `offline` (offline24 bez przypadku, art. 106nda ust. 1 ustawy o VAT).
    tryb: str = "online"
    #: Id odrzuconej faktury, którą zastępuje ta (napis z listy wyboru; pusty napis to brak zastępowania).
    zastepuje_fakture_id: str = ""
    #: Potwierdzenie innej daty sprzedaży niż na odrzuconej; niezaznaczone pole to `nie`.
    potwierdzono_zmiane_daty: bool = False

    @property
    def znaczniki_widoku(self) -> dict[str, Any]:
        return {
            "tp": "tak" if self.tp else "nie",
            "zbycie_srodka_trwalego": "tak" if self.zbycie_srodka_trwalego else "nie",
            "gtu": self.gtu,
            "tryb": self.tryb,
            "zastepuje": self.zastepuje_fakture_id,
            "zmiana_daty": "tak" if self.potwierdzono_zmiane_daty else "nie",
        }

    @property
    def wiersze_widoku(self) -> list[dict[str, str]]:
        """Pozycje jako napisy do ponownego narysowania formularza."""
        return [
            {
                "nazwa": str(p["nazwa"]),
                "ilosc": str(p["ilosc"]),
                "jm": str(p["jm"]),
                "cena_netto": str(p["cena_netto"]),
                "stawka_vat": str(p["stawka_vat"]),
                "zalacznik_15": "tak" if p["zalacznik_15"] else "nie",
                "towar_zal15": str(p.get("towar_zal15") or ""),
                "oss_rodzaj": str(p["oss_rodzaj"]),
                "oss_stawka_panstwa": str(p["oss_stawka_panstwa"]),
                "oss_zrodlo_stawki": str(p["oss_zrodlo_stawki"]),
            }
            for p in self.pozycje
        ]

    @property
    def pola_widoku(self) -> dict[str, str]:
        flagi = (
            "usluga_budowlana", "usluga_art19a_5pkt4", "usluga_art19a_ust3_4", "usluga_okresowa", "potwierdzenie_wywozu"
        )
        widok = {k: str(v) for k, v in self.pola.items() if k not in flagi}
        for flaga in flagi:
            widok[flaga] = "tak" if self.pola.get(flaga) else "nie"
        widok["faktura_do_paragonu"] = "tak" if self.pola.get("faktura_do_paragonu") else "nie"
        return widok


TRYBY_WYSTAWIENIA = ("online", "offline")


def zastepowane_do_wyboru(cfg: Any, conn: Any, seria: str, *, kontekst: Any) -> list[dict[str, str]]:
    """Odrzucone faktury serii `seria`, których nic jeszcze nie zastąpiło: lista wyboru „zastępuje odrzuconą”."""
    return [
        {"id": str(o.faktura_id), "etykieta": f"{o.numer} ({o.nabywca_nazwa or 'bez nazwy'}, {o.brutto or '-'} zł)"}
        for o in polecenia.pobierz_odrzucone_faktury(cfg, conn, kontekst=kontekst)
        if o.seria == seria and o.do_zalatwienia
    ]


def _tryb_wystawienia(napis: str) -> str:
    if napis not in TRYBY_WYSTAWIENIA:
        raise HTTPException(status_code=400, detail="Tryb wystawienia: wybierz online albo offline24.")
    return napis


def _tak_nie(napis: str, pole: str) -> bool:
    if napis not in TAK_NIE:
        raise HTTPException(status_code=400, detail=f"Pole „{pole}”: wybierz tak albo nie.")
    return napis == "tak"


def _kody_gtu(gtu: list[str]) -> tuple[str, ...]:
    try:
        return tuple(sorted(kody_gtu(gtu)))
    except ValueError as blad:
        raise HTTPException(status_code=400, detail=f"Pole „GTU”: {blad}") from blad


async def formularz_faktury(
    request: Request,
    rok: str = Form(""),
    nabywca_nip: str = Form(""),
    termin: str = Form(""),
    nabywca_nazwa: str = Form(""),
    nabywca_adres_l1: str = Form(""),
    nabywca_adres_l2: str = Form(""),
    miejsce_wystawienia: str = Form(""),
    data_wystawienia: str = Form(""),
    data_sprzedazy: str = Form(""),
    tryb_vat: str = Form(""),
    usluga_budowlana: str = Form("nie"),
    usluga_art19a_5pkt4: str = Form("nie"),
    usluga_art19a_ust3_4: str = Form("nie"),
    usluga_okresowa: str = Form("nie"),
    potwierdzenie_wywozu: str = Form("nie"),
    okres_od: str = Form(""),
    okres_do: str = Form(""),
    tp: str = Form("nie"),
    zbycie_srodka_trwalego: str = Form("nie"),
    dostawa_srodka_trwalego: str = Form(""),
    gtu: list[str] = Form([]),
    tryb: str = Form(""),
    zastepuje_fakture_id: str = Form(""),
    potwierdzono_zmiane_daty: str = Form("nie"),
    sprzedawca_adres_l1: str = Form(""),
    sprzedawca_adres_l2: str = Form(""),
    waluta: str = Form(""),
    nabywca_kod_kraju: str = Form(""),
    nabywca_rodzaj_id: str = Form(""),
    nabywca_rozlicza_podatek: str = Form(""),
    vat_ue_posrednik: str = Form(""),
    vat_ue_ostatni: str = Form(""),
    jst: str = Form(""),
    jst_nip: str = Form(""),
    jst_nazwa: str = Form(""),
    gv: str = Form(""),
    gv_nip: str = Form(""),
    gv_nazwa: str = Form(""),
    faktura_do_paragonu: str = Form("nie"),
    zwolnienie_sme_kraj: str = Form(""),
    kurs_vat: str = Form(""),
    tabela_vat: str = Form(""),
    data_publikacji_vat: str = Form(""),
    kurs_pit: str = Form(""),
    tabela_pit: str = Form(""),
    data_publikacji_pit: str = Form(""),
    poz_nazwa: list[str] = Form([]),
    poz_ilosc: list[str] = Form([]),
    poz_jm: list[str] = Form([]),
    poz_cena_netto: list[str] = Form([]),
    poz_stawka_vat: list[str] = Form([]),
    poz_zalacznik_15: list[str] = Form([]),
    poz_towar_zal15: list[str] = Form([]),
    poz_id: list[str] = Form([]),
    poz_oss_rodzaj: list[str] = Form([]),
    poz_oss_stawka_panstwa: list[str] = Form([]),
    poz_oss_zrodlo_stawki: list[str] = Form([]),
) -> FormularzFaktury:
    """Zależność FastAPI: pola formularza kreatora jako `FormularzFaktury`."""
    if poz_id:
        pola_formularza = await request.form()
        poz_stawka_vat = [str(pola_formularza.get(f"stawka_{i}", "")) for i in poz_id]
        poz_zalacznik_15 = [str(pola_formularza.get(f"zal15_{i}", "")) for i in poz_id]
        poz_towar_zal15 = [str(pola_formularza.get(f"towar_{i}", "")) for i in poz_id]
    # Brak list OSS w żądaniu to brak oznaczenia we wszystkich wierszach, nie wartość domyślna:
    # domena i tak odmawia tam, gdzie oznaczenie jest wymagane (konsument z UE).
    oss_rodzaje = poz_oss_rodzaj or [""] * len(poz_nazwa)
    oss_stawki = poz_oss_stawka_panstwa or [""] * len(poz_nazwa)
    oss_zrodla = poz_oss_zrodlo_stawki or [""] * len(poz_nazwa)
    kolumny = (
        poz_nazwa,
        poz_ilosc,
        poz_jm,
        poz_cena_netto,
        poz_stawka_vat,
        poz_zalacznik_15,
        poz_towar_zal15 or [""] * len(poz_nazwa),
        oss_rodzaje,
        oss_stawki,
        oss_zrodla,
    )
    if len({len(k) for k in kolumny}) != 1:
        raise HTTPException(status_code=400, detail="Wiersze pozycji są niekompletne (różna liczba pól).")
    # Brak waluty, kraju albo rodzaju identyfikatora to odmowa, nie wartość domyślna:
    # program nie zgaduje, że faktura jest krajowa.
    if not waluta.strip():
        raise HTTPException(status_code=400, detail="Pole „waluta”: podaj kod waluty (PLN dla faktury krajowej).")
    if not nabywca_kod_kraju.strip():
        raise HTTPException(status_code=400, detail="Pole „kraj nabywcy”: podaj dwuliterowy kod kraju.")
    if nabywca_rodzaj_id.strip() not in ETYKIETY_RODZAJOW_ID:
        raise HTTPException(
            status_code=400,
            detail=f"Pole „rodzaj identyfikatora nabywcy”: wybierz jedną z wartości {list(ETYKIETY_RODZAJOW_ID)}.",
        )
    pola: dict[str, Any] = {
        "waluta": waluta.strip(),
        "nabywca_kod_kraju": nabywca_kod_kraju.strip(),
        "nabywca_rodzaj_id": nabywca_rodzaj_id.strip(),
        "nabywca_rozlicza_podatek": nabywca_rozlicza_podatek.strip(),
        "vat_ue_posrednik": vat_ue_posrednik.strip(),
        "vat_ue_ostatni": vat_ue_ostatni.strip(),
        "jst": jst.strip(),
        "jst_nip": jst_nip.strip(),
        "jst_nazwa": jst_nazwa.strip(),
        "gv": gv.strip(),
        "gv_nip": gv_nip.strip(),
        "gv_nazwa": gv_nazwa.strip(),
        "faktura_do_paragonu": _tak_nie(faktura_do_paragonu.strip(), "faktura do paragonu"),
        "zwolnienie_sme_kraj": zwolnienie_sme_kraj.strip(),
        "kurs_vat": kurs_vat,
        "tabela_vat": tabela_vat,
        "data_publikacji_vat": data_publikacji_vat,
        "kurs_pit": kurs_pit,
        "tabela_pit": tabela_pit,
        "data_publikacji_pit": data_publikacji_pit,
        "nabywca_nazwa": nabywca_nazwa,
        "nabywca_adres_l1": nabywca_adres_l1,
        "nabywca_adres_l2": nabywca_adres_l2,
        "miejsce_wystawienia": miejsce_wystawienia,
        "data_wystawienia": data_wystawienia,
        "data_sprzedazy": data_sprzedazy,
        "tryb_vat": tryb_vat,
        "sprzedawca_adres_l1": sprzedawca_adres_l1,
        "sprzedawca_adres_l2": sprzedawca_adres_l2,
        "usluga_budowlana": _tak_nie(usluga_budowlana, "usługa budowlana"),
        "usluga_art19a_5pkt4": _tak_nie(usluga_art19a_5pkt4, "usluga z art. 19a ust. 5 pkt 4"),
        "usluga_art19a_ust3_4": _tak_nie(usluga_art19a_ust3_4, "usluga z art. 19a ust. 3 i 4"),
        "usluga_okresowa": _tak_nie(usluga_okresowa, "usluga rozliczana w okresach"),
        # Pusta odpowiedź to brak odpowiedzi: formularz jej nie domyśla, a sprzedaż bez „Tak” liczy się jak zwykła.
        "dostawa_srodka_trwalego": dostawa_srodka_trwalego.strip(),
        "potwierdzenie_wywozu": _tak_nie(potwierdzenie_wywozu, "potwierdzenie wywozu poza UE"),
        "okres_od": okres_od.strip(),
        "okres_do": okres_do.strip(),
    }
    pozycje = [
        {
            "nazwa": nazwa,
            "ilosc": ilosc,
            "jm": jm,
            "cena_netto": cena,
            "stawka_vat": stawka,
            "zalacznik_15": _tak_nie(zal15, "załącznik 15"),
            "towar_zal15": towar.strip(),
            "oss_rodzaj": rodzaj.strip(),
            "oss_stawka_panstwa": stawka_panstwa.strip(),
            "oss_zrodlo_stawki": zrodlo.strip(),
        }
        for nazwa, ilosc, jm, cena, stawka, zal15, towar, rodzaj, stawka_panstwa, zrodlo in zip(*kolumny, strict=True)
    ]
    return FormularzFaktury(
        rok=rok.strip(),
        nabywca_nip=nabywca_nip.strip(),
        termin=termin.strip(),
        pola=pola,
        pozycje=pozycje,
        tp=_tak_nie(tp, "podmiot powiązany (TP)"),
        zbycie_srodka_trwalego=_tak_nie(zbycie_srodka_trwalego, "zbycie własnego środka trwałego w zawieszeniu"),
        gtu=_kody_gtu(gtu),
        tryb=_tryb_wystawienia(tryb),
        zastepuje_fakture_id=zastepuje_fakture_id.strip(),
        potwierdzono_zmiane_daty=_tak_nie(potwierdzono_zmiane_daty, "potwierdzam inną datę sprzedaży"),
    )

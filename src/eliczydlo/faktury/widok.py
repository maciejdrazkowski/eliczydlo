"""Widok listy faktur sprzedaży i wznowienia przerwanego szkicu — ekran
Faktury sprzedaży GUI (lista ze statusem i obsługa przerwanego szkicu).

Ten moduł NIE zapisuje niczego (funkcje czysto odczytowe) — analogicznie
do `kpir.widok`: GUI odbiera gotowe struktury, nigdy
samo nie interpretuje statusu ani nie liczy sum.

`szkic_do_wznowienia` odtwarza pełną treść niedokończonego szkicu
(nagłówek + pozycje, wraz ze znacznikiem załącznika 15 — migracja 0011)
z bazy: `faktury.wystaw.wystaw` zapisuje nagłówek i pozycje faktury
PRZED próbą wysyłki do KSeF (patrz docstring modułu `faktury.wystaw`,
krok przed krokiem 6), więc przerwanie w trakcie/po wysyłce zostawia
te dane kompletne i wiarygodne do odtworzenia w kreatorze — nie zgadywanie."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.faktury import numeracja
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.oss.model import OssPozycja

#: status w `faktura_sprzedazy` -> opis dla użytkownika („robocza /
#: przerwana — do dokończenia / wysłana / przyjęta / offline”). Jedyne
#: miejsce tłumaczące status na
#: tekst — GUI wyświetla wyłącznie `status_opis`, nigdy nie interpretuje
#: kodu statusu samo.
_OPIS_STATUSU: dict[str, str] = {
    "robocza": "przerwana — do dokończenia",
    "wyslana": "wysłana",
    "przyjeta": "przyjęta",
    # Odrzucona przez KSeF — faktura nie istnieje w rejestrze
    # krajowym i nie jest zaksięgowana. Powód odmowy trzyma kolumna
    # `powod_odrzucenia`. Samo słowo „odrzucona" nie mówi, co zrobić, a
    # ten status ZAWSZE czegoś wymaga.
    "odrzucona": "odrzucona przez KSeF — wymaga faktury zastępczej",
    "offline": "offline",
}


def _opis_statusu(status: str) -> str:
    return _OPIS_STATUSU.get(status, status)


@dataclass(frozen=True)
class WierszFaktury:
    id: int
    numer: str
    data_wystawienia: str | None
    nabywca_nazwa: str | None
    nabywca_nip: str | None
    brutto: Decimal | None
    status: str
    status_opis: str
    nr_ksef: str | None
    sciezka_pdf: str | None
    #: Opis tego, czego tej fakturze brakuje w księgach — pusty
    #: napis znaczy „komplet". `faktury_roku` zostawia go pustym,
    #: bo ten moduł celowo nie zagląda do KPiR ani do rejestru VAT
    #: (`faktury` nie zależy od `kpir`); wypełnia go dopiero
    #: `uslugi.faktury.wiersze_roku_z_brakami`, czyli warstwa,
    #: której wolno sklejać oba obszary.
    braki_ksiegowania: str = ""
    #: Kod waluty faktury (`faktura_sprzedazy.waluta`). `brutto` jest w tej walucie.
    waluta: str = "PLN"
    #: Czy przy fakturze nie zapisano GTU albo TP (NULL: wystawiona przed migracją 0316). Okno i strona
    #: pytają o oznaczenia przy dokończeniu tylko wtedy, bez podsuwania wartości domyślnej.
    oznaczenia_brak: bool = False
    #: Faktura w walucie bez kursu KPiR: usługa okresowa wystawiona przed końcem okresu. Okno i strona pokazują
    #: uzupełnienie tylko wtedy; ta sama reguła co usługa `uslugi.kursy.uzupelnij_kurs_sprzedazy`.
    potrzebuje_kursu: bool = False
    #: Środowisko KSeF zapisane przy fakturze offline (`srodowisko_offline`, migracja 0277). None, gdy go nie ma.
    #: Okno i strona pokazują je przed zmianą, żeby człowiek widział stare i nowe środowisko.
    srodowisko_offline: str | None = None
    #: Seria faktury (`FV`, `FK`, `ZAL`, `ROZ`). Ponowienie korekty w spółce wyłącza przycisk w `uslugi`.
    seria: str = "FV"
    #: Szkic, którego ostatnia próba wysyłki została zamknięta jako „nie doszła” (wynik `WYNIK_NIE_DOSZLA`).
    #: Tylko taki szkic można wysłać ponownie tą samą treścią. Okno i strona pokazują akcję wyłącznie wtedy.
    ponowienie_mozliwe: bool = False
    #: Szkic, który można zamknąć jako odrzucony (`faktury zamknij-szkic`): robocza, bez numeru KSeF. Szkic bez próby
    #: wysyłki (z zapisanym nabywcą) zamyka się w każdym trybie. Szkic po próbie wymaga trybu online, a jego ostatnia
    #: próba jest otwarta albo zamknięta jako „nie doszła”.
    zamkniecie_mozliwe: bool = False
    #: Środowisko ostatniej próby tej faktury (`proba_wysylki_ksef.srodowisko`). Ponowienie idzie tam, a potwierdzenie
    #: na stronie i w oknie je nazywa. None, gdy faktura nie była wysyłana.
    srodowisko_proby: str | None = None
    #: Dokończenie tej faktury w księgach spółki wymaga formy zapłaty zaliczki (ZAL). Wypełnia
    #: `uslugi.ksiegi_dokumenty.wiersze_roku_z_brakami_w_ksiegach` tą samą funkcją co przy wystawieniu.
    forma_zaplaty_wymagana: bool = False


def faktury_roku(conn: sqlite3.Connection, rok: int) -> tuple[WierszFaktury, ...]:
    """Wszystkie faktury sprzedaży `rok`, najnowsza (najwyższy nr_w_roku)
    pierwsza — kolejność naturalna dla listy w GUI (świeże wystawienia na
    górze, w tym ewentualny przerwany szkic, który wymaga uwagi)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT f.*, (
            f.status = 'robocza'
            AND (
                SELECT p.wynik FROM proba_wysylki_ksef AS p
                WHERE p.faktura_id = f.id ORDER BY p.id DESC LIMIT 1
            ) = ?
        ) AS ponowienie_mozliwe,
        (
            f.status = 'robocza' AND f.nr_ksef IS NULL AND (
                (
                    f.nabywca_nazwa IS NOT NULL
                    AND NOT EXISTS (SELECT 1 FROM proba_wysylki_ksef AS p WHERE p.faktura_id = f.id)
                )
                OR (
                    f.tryb_wystawienia = 'online'
                    AND EXISTS (SELECT 1 FROM proba_wysylki_ksef AS p WHERE p.faktura_id = f.id)
                    AND (
                        SELECT p.zakonczono_ts IS NULL OR p.wynik = ? FROM proba_wysylki_ksef AS p
                        WHERE p.faktura_id = f.id ORDER BY p.id DESC LIMIT 1
                    )
                )
            )
        ) AS zamkniecie_mozliwe,
        (
            SELECT p.srodowisko FROM proba_wysylki_ksef AS p
            WHERE p.faktura_id = f.id ORDER BY p.id DESC LIMIT 1
        ) AS srodowisko_proby
        FROM faktura_sprzedazy AS f
        WHERE f.rok = ?
        ORDER BY f.nr_w_roku DESC
        """,
        (ksef_proba.WYNIK_NIE_DOSZLA, ksef_proba.WYNIK_NIE_DOSZLA, rok),
    ).fetchall()
    return tuple(
        WierszFaktury(
            id=w["id"],
            numer=w["numer"],
            data_wystawienia=w["data_wystawienia"],
            nabywca_nazwa=w["nabywca_nazwa"],
            nabywca_nip=w["nabywca_nip"],
            brutto=Decimal(w["brutto"]) if w["brutto"] is not None else None,
            status=w["status"],
            status_opis=_opis_statusu(w["status"]),
            nr_ksef=w["nr_ksef"],
            sciezka_pdf=w["sciezka_pdf"],
            waluta=w["waluta"],
            oznaczenia_brak=w["gtu"] is None or w["tp"] is None,
            potrzebuje_kursu=bool(
                w["waluta"] != "PLN"
                and w["kurs_pit_nbp"] is None
                and w["usluga_okresowa"]
                and w["status"] in ("wyslana", "przyjeta", "offline")
            ),
            srodowisko_offline=w["srodowisko_offline"],
            seria=w["seria"],
            ponowienie_mozliwe=bool(w["ponowienie_mozliwe"]),
            zamkniecie_mozliwe=bool(w["zamkniecie_mozliwe"]),
            srodowisko_proby=w["srodowisko_proby"],
        )
        for w in wiersze
    )


@dataclass(frozen=True)
class PozycjaZal15:
    """Pozycja faktury z załącznikiem nr 15 i jej rodzaj: `True` towar, `False` usługa, `None` nie podano."""

    lp: int
    nazwa: str
    towar_zal15: bool | None


def pozycje_zal15(conn: sqlite3.Connection, faktura_id: int) -> tuple[PozycjaZal15, ...]:
    """Pozycje faktury z załącznikiem nr 15 po numerze pozycji. Karta faktury pokazuje z nich sekcję rodzaju;
    faktura bez takiej pozycji ma pusty wynik."""
    wiersze = conn.execute(
        "SELECT lp, nazwa, towar_zal15 FROM pozycja_faktury_sprzedazy "
        "WHERE faktura_id = ? AND zalacznik_15 = 1 ORDER BY lp",
        (faktura_id,),
    ).fetchall()
    return tuple(
        PozycjaZal15(lp=lp, nazwa=nazwa, towar_zal15=None if towar is None else bool(towar))
        for lp, nazwa, towar in wiersze
    )


def _oss_z_wiersza(rodzaj: str | None, stawka: str | None, zrodlo: str | None) -> OssPozycja | None:
    """Oznaczenie OSS odtworzone z kolumn zapisu; brak rodzaju to pozycja poza OSS, bez zgadywania."""
    if rodzaj is None:
        return None
    return OssPozycja(
        rodzaj=rodzaj,
        stawka_panstwa=None if stawka is None else Decimal(stawka),
        zrodlo=zrodlo,
    )


@dataclass(frozen=True)
class PozycjaSzkicu:
    lp: int
    nazwa: str
    ilosc: Decimal
    jm: str
    cena_netto: Decimal
    stawka_vat: str
    zalacznik_15: bool
    #: Oznaczenie OSS z zapisu (rodzaj i stawka państwa z zapisem wprost); None to pozycja poza OSS.
    oss: OssPozycja | None
    #: Rodzaj z załącznika nr 15 (towar `True`, usługa `False`), `None` gdy nie podano.
    towar_zal15: bool | None = None


@dataclass(frozen=True)
class SzkicDoWznowienia:
    """Treść niedokończonego szkicu gotowa do wstępnego wypełnienia
    kreatora — `faktury.numeracja.SzkicFaktury` niesie tylko numer/id;
    to jest jego rozszerzenie o resztę nagłówka i pozycje."""

    id: int
    numer: str
    rok: int
    nabywca_nip: str | None
    nabywca_nazwa: str | None
    #: `nabywca_adres` w `faktura_sprzedazy` jest zapisywany jako
    #: `f"{adres_l1}, {adres_l2}"` (patrz `faktury.wystaw.wystaw`) —
    #: rozdzielenie z powrotem na dwie linie jest więc odwrotnością TEGO
    #: SAMEGO formatu, nie zgadywaniem. Gdy pole jest puste (szkic bez
    #: jeszcze zbudowanych danych nagłówka), obie linie są puste.
    nabywca_adres_l1: str
    nabywca_adres_l2: str
    tryb_vat: str | None
    pozycje: tuple[PozycjaSzkicu, ...]
    #: Reszta nagłówka zapisana ze szkicem. `None`, gdy przerwanie nastąpiło przed zapisem treści.
    data_wystawienia: str | None
    data_sprzedazy: str | None
    waluta: str | None
    nabywca_kod_kraju: str | None
    nabywca_rodzaj_id: str | None
    usluga_budowlana: bool
    usluga_art19a_5pkt4: bool
    usluga_okresowa: bool
    potwierdzenie_wywozu: bool
    #: Okres rozliczeniowy usługi z art. 19a ust. 5 pkt 4 albo ust. 3 i 4 (ISO); `None`, gdy szkic go nie niesie.
    okres_od: str | None
    okres_do: str | None
    usluga_art19a_ust3_4: bool
    vat_ue_posrednik: bool
    faktura_do_paragonu: bool
    #: Pola niżej to `None` także dla szkicu sprzed migracji 0336, który ich nie zapisywał.
    miejsce_wystawienia: str | None
    #: ISO `RRRR-MM-DD`.
    termin_platnosci: str | None
    #: „tak” albo „nie”, zapisane z formularza.
    nabywca_rozlicza_podatek: str | None
    vat_ue_ostatni: str | None
    zwolnienie_sme_kraj: str | None
    tryb_wystawienia: str | None
    #: Faktura odrzucona, którą szkic zastępuje (wskazanie zapisane w szkicu). `None`, gdy szkic nikogo nie zastępuje.
    zastepuje_numer: str | None
    zastepuje_nabywca_nazwa: str | None


def _adres_nabywcy(adres_zlaczony: str | None, sciezka_xml: str | None) -> tuple[str, str]:
    """Dwie linie adresu nabywcy. Baza trzyma adres sklejony ', ', a linia 1 może mieć własny przecinek, więc
    rozcięcie na pierwszym przecinku dawałoby zły podział. Linie czytamy z XML szkicu (Podmiot2/Adres). Bez pliku
    cały adres idzie do linii 1, a linia 2 zostaje pusta: formularz każe ją uzupełnić, bez zgadywania."""
    if not adres_zlaczony:
        return "", ""
    if sciezka_xml is None or not Path(sciezka_xml).is_file():
        return adres_zlaczony.removesuffix(", "), ""
    drzewo = etree.parse(sciezka_xml)
    l1 = drzewo.xpath("/*/*[local-name()='Podmiot2']/*[local-name()='Adres']/*[local-name()='AdresL1']/text()")
    l2 = drzewo.xpath("/*/*[local-name()='Podmiot2']/*[local-name()='Adres']/*[local-name()='AdresL2']/text()")
    return (str(l1[0]) if l1 else ""), (str(l2[0]) if l2 else "")


def szkic_do_wznowienia(conn: sqlite3.Connection, rok: int) -> SzkicDoWznowienia | None:
    """`None`, gdy nie ma niedokończonego szkicu dla `rok` — kreator
    wystawia wtedy nową fakturę normalnie. W przeciwnym razie zwraca
    pełną treść do jawnego pokazania w kreatorze, zakres
    zadania punkt 6: "Kreator ma pokazać wznowienie jawnie")."""
    szkic = numeracja.niedokonczony_szkic(conn, rok)
    if szkic is None:
        return None

    conn.row_factory = sqlite3.Row
    naglowek = conn.execute(
        "SELECT nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, data_wystawienia, data_sprzedazy, waluta, "
        "nabywca_kod_kraju, nabywca_rodzaj_id, usluga_budowlana, usluga_art19a_5pkt4, usluga_okresowa, "
        "potwierdzenie_wywozu, okres_od, okres_do, usluga_art19a_ust3_4, vat_ue_posrednik, faktura_do_paragonu, "
        "miejsce_wystawienia, termin_platnosci, nabywca_rozlicza_podatek, vat_ue_ostatni, "
        "zwolnienie_sme_kraj, tryb_wystawienia, sciezka_xml "
        "FROM faktura_sprzedazy WHERE id = ?",
        (szkic.id,),
    ).fetchone()

    adres_l1, adres_l2 = _adres_nabywcy(naglowek["nabywca_adres"], naglowek["sciezka_xml"])

    wiersze_pozycji = conn.execute(
        "SELECT lp, nazwa, ilosc, jm, cena_netto, stawka_vat, zalacznik_15, towar_zal15, "
        "oss_rodzaj, oss_stawka_panstwa, oss_zrodlo_stawki "
        "FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? ORDER BY lp",
        (szkic.id,),
    ).fetchall()
    pozycje = tuple(
        PozycjaSzkicu(
            lp=p["lp"],
            nazwa=p["nazwa"],
            ilosc=Decimal(p["ilosc"]),
            jm=p["jm"],
            cena_netto=Decimal(p["cena_netto"]),
            stawka_vat=p["stawka_vat"],
            zalacznik_15=bool(p["zalacznik_15"]),
            towar_zal15=None if p["towar_zal15"] is None else bool(p["towar_zal15"]),
            oss=_oss_z_wiersza(p["oss_rodzaj"], p["oss_stawka_panstwa"], p["oss_zrodlo_stawki"]),
        )
        for p in wiersze_pozycji
    )

    zastepowana = conn.execute(
        "SELECT z.numer, z.nabywca_nazwa FROM faktura_sprzedazy AS s "
        "JOIN faktura_sprzedazy AS z ON z.id = s.zastepuje_fakture_id WHERE s.id = ?",
        (szkic.id,),
    ).fetchone()

    return SzkicDoWznowienia(
        id=szkic.id,
        numer=szkic.numer,
        rok=szkic.rok,
        nabywca_nip=naglowek["nabywca_nip"],
        nabywca_nazwa=naglowek["nabywca_nazwa"],
        nabywca_adres_l1=adres_l1,
        nabywca_adres_l2=adres_l2,
        tryb_vat=naglowek["tryb_vat"],
        pozycje=pozycje,
        data_wystawienia=naglowek["data_wystawienia"],
        data_sprzedazy=naglowek["data_sprzedazy"],
        waluta=naglowek["waluta"],
        nabywca_kod_kraju=naglowek["nabywca_kod_kraju"],
        nabywca_rodzaj_id=naglowek["nabywca_rodzaj_id"],
        usluga_budowlana=bool(naglowek["usluga_budowlana"]),
        usluga_art19a_5pkt4=bool(naglowek["usluga_art19a_5pkt4"]),
        usluga_okresowa=bool(naglowek["usluga_okresowa"]),
        potwierdzenie_wywozu=bool(naglowek["potwierdzenie_wywozu"]),
        okres_od=naglowek["okres_od"],
        okres_do=naglowek["okres_do"],
        usluga_art19a_ust3_4=bool(naglowek["usluga_art19a_ust3_4"]),
        vat_ue_posrednik=bool(naglowek["vat_ue_posrednik"]),
        faktura_do_paragonu=bool(naglowek["faktura_do_paragonu"]),
        miejsce_wystawienia=naglowek["miejsce_wystawienia"],
        termin_platnosci=naglowek["termin_platnosci"],
        nabywca_rozlicza_podatek=naglowek["nabywca_rozlicza_podatek"],
        vat_ue_ostatni=naglowek["vat_ue_ostatni"],
        zwolnienie_sme_kraj=naglowek["zwolnienie_sme_kraj"],
        tryb_wystawienia=naglowek["tryb_wystawienia"],
        zastepuje_numer=None if zastepowana is None else zastepowana[0],
        zastepuje_nabywca_nazwa=None if zastepowana is None else zastepowana[1],
    )

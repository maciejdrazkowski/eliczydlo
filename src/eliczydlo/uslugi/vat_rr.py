"""Faktura VAT RR (art. 116 ustawy o VAT): rolnik ryczałtowy, wystawienie faktury, zapłata i księgowanie.

JEDNA funkcja dla wiersza poleceń, okna i strony (reguła 4 `AGENTS.md`).

Wystawienie zapisuje tylko dokument RR we własnej serii numeracji. Faktura nie wchodzi do
zakupów ani do KPiR, dopóki nie ma zapłaty, bo od niej zależy prawo do zwrotu (art. 116 ust. 6).
Zapłata robi wszystko naraz w jednej transakcji: wiersz `faktura_zakupu`, koszt w KPiR
i wiersz rejestru VAT zakupu. Jeśli zwrot nie wchodzi do odliczenia, wiersz rejestru ma
prawo `brak` i pusty K_42/K_43, a koszt w KPiR jest brutto (netto plus zwrot).

Dla KPiR zakup spoza KSeF czyta koszt z `netto_pln` i `vat_obcy_pln` (flaga
`vat_obcy_do_kosztow`), więc zwrot idzie tam jako VAT dokumentu. Zakup poza KSeF nie
przyjmuje `vat_nieodliczony`, stąd ta droga.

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
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import kwota_slownie
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury import rr_pdf
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat import vat_rr as dom
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi.kpir import opis_kosztu_zakupu, wymagaj_ksiege_podatkowej, wymagaj_przed_zakonczeniem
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


@dataclass(frozen=True)
class WynikZaplatyRR:
    faktura_rr_id: int
    faktura_zakupu_id: int
    numer: str
    ma_prawo_odliczenia: bool
    powod: str
    #: Okres VAT, w którym zwrot wchodzi do podatku naliczonego (miesiąc zapłaty), także gdy
    #: prawa brak: wtedy wiersz rejestru ma prawo `brak`, a w okresie nic nie idzie do K_42/K_43.
    okres_vat: str
    rejestr_zakup_id: int
    kpir_wpis_id: int
    koszt_kpir: Decimal
    opis_kosztu: str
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


def _dziesietna(tekst: str, pole: str) -> Decimal:
    czysty = tekst.strip()
    if not _DZIESIETNA.match(czysty):
        raise NieprawidloweDaneError(f"{pole}: {tekst!r} nie jest dodatnią liczbą.", kod="rr.liczba_zle_dane")
    wartosc = Decimal(czysty.replace(",", "."))
    if wartosc <= 0:
        raise NieprawidloweDaneError(f"{pole} musi być dodatnie.", kod="rr.liczba_zle_dane")
    return wartosc


def _wymagany_tekst(tekst: str, pole: str) -> str:
    czysty = tekst.strip()
    if not czysty:
        raise NieprawidloweDaneError(f"Pole {pole} jest puste.", kod="rr.pole_puste")
    return czysty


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


def wystaw_fakture(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rolnik_id: int,
    data_nabycia: date,
    data_wystawienia: date,
    produkt: str,
    jednostka: str,
    ilosc: str,
    cena: str,
    zwiazane_z_dostawa: bool,
) -> WynikRR:
    """Wystawia fakturę VAT RR poza KSeF i zapisuje ją w serii RR. Nie księguje jej:
    księgowanie i prawo do zwrotu przychodzą z zapłatą (`zaplac_fakture`).

    Odmowy, zanim cokolwiek zapisze się w bazie: rolnik wskazał nabywcę w KSeF (art. 116
    ust. 3i), data wystawienia poza 7 dniem od nabycia (ust. 5b), brak stawki zwrotu na
    dzień nabycia (program nie zgaduje stawki)."""
    wymagaj_ksiege_podatkowej(cfg)
    rolnik = _rolnik(conn, rolnik_id)
    if rolnik[5] == 1:
        raise NieprawidloweDaneError(
            "Rolnik wskazał nabywcę w KSeF, więc faktura VAT RR idzie wyłącznie przez KSeF (art. 116 ust. 3i "
            "ustawy o VAT). Program nie wystawia jej poza KSeF.",
            kod="rr.rolnik_wskazany_w_ksef",
        )
    if data_wystawienia < data_nabycia:
        raise NieprawidloweDaneError("Faktura VAT RR nie może być wystawiona przed nabyciem.", kod="rr.data_wystawienia")
    if data_wystawienia > dom.najpozniej_wystawiona(data_nabycia):
        raise NieprawidloweDaneError(
            f"Faktura VAT RR wystawiana najpóźniej 7. dnia od nabycia ({data_nabycia.isoformat()}), czyli do "
            f"{dom.najpozniej_wystawiona(data_nabycia).isoformat()} (art. 116 ust. 5b ustawy o VAT).",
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
    cena_dec = _dziesietna(cena, "cena jednostkowa")
    produkt_czysty = _wymagany_tekst(produkt, "produkt")
    jednostka_czysta = _wymagany_tekst(jednostka, "jednostka miary")
    netto = (ilosc_dec * cena_dec).quantize(dom.GROSZ, rounding=ROUND_HALF_UP)
    zwrot = dom.zwrot(netto, stawka)
    rok = data_wystawienia.year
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
                zwiazane_z_dostawa, produkt, jednostka, ilosc, cena_jednostkowa, wartosc_netto,
                stawka_zwrotu, kwota_zwrotu, wartosc_brutto
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                jednostka_czysta,
                str(ilosc_dec),
                str(cena_dec),
                str(zwrot.netto),
                str(stawka),
                str(zwrot.kwota),
                str(zwrot.brutto),
            ),
        )
        faktura_id = int(cursor.lastrowid or 0)
    return WynikRR(
        id=faktura_id,
        numer=numer,
        wartosc_netto=zwrot.netto,
        kwota_zwrotu=zwrot.kwota,
        wartosc_brutto=zwrot.brutto,
        stawka=stawka,
    )


def zaplac_fakture(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_rr_id: int,
    data_zaplaty: date,
    forma: str,
    rachunek: str | None,
) -> WynikZaplatyRR:
    """Zapisuje zapłatę faktury RR i księguje ją: wiersz zakupu, KPiR i rejestr VAT.

    Forma `przelew` wymaga numeru rachunku, na który poszła zapłata. Forma `gotowka` idzie
    też do zapłat bez rachunku. Zapłata nie może być wcześniejsza niż wystawienie faktury:
    dokument zapłaty ma nieść numer faktury (art. 116 ust. 6 pkt 3).

    Okres zwrotu w rejestrze to miesiąc zapłaty (art. 116 ust. 6: rozliczenie za okres, w którym
    dokonano zapłaty). Termin zapłaty nie jest warunkiem, więc zapłata po kilku tygodniach nie
    odbiera prawa, jeśli są spełnione warunki z ust. 6.

    KPiR liczy zakup w roku wystawienia (zasada zwykłej faktury zakupu), więc zapłata w innym
    roku niż wystawienie odmawia z komunikatem z KPiR, a nie wchodzi w zły rok."""
    wymagaj_ksiege_podatkowej(cfg)
    if forma not in dom.FORMY_ZAPLATY:
        raise NieprawidloweDaneError(f"Forma zapłaty {forma!r}: dozwolone przelew albo gotowka.", kod="rr.forma_zaplaty")
    if forma == "przelew":
        if rachunek is None or not rachunek.strip():
            raise NieprawidloweDaneError("Zapłata przelewem wymaga numeru rachunku, na który poszła.", kod="rr.brak_rachunku")
        rachunek_zaplaty: str | None = dom.znormalizuj_rachunek(rachunek)
    else:
        if rachunek is not None and rachunek.strip():
            raise NieprawidloweDaneError("Zapłata gotówką nie ma rachunku. Usuń rachunek.", kod="rr.rachunek_przy_gotowce")
        rachunek_zaplaty = None
    wiersz = conn.execute(
        "SELECT rolnik_id, numer, data_nabycia, data_wystawienia, zwiazane_z_dostawa, wartosc_netto, "
        "kwota_zwrotu, wartosc_brutto, faktura_zakupu_id FROM faktura_rr WHERE id = ?",
        (faktura_rr_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma faktury VAT RR o id={faktura_rr_id}.", kod="rr.brak_faktury")
    rolnik_id, numer, data_nabycia_txt, data_wystawienia_txt, zwiazane, netto_txt, zwrot_txt, brutto_txt, zaksiegowana = tuple(
        wiersz
    )
    if zaksiegowana is not None:
        raise NieprawidloweDaneError(f"Faktura {numer} jest już zapłacona i zaksięgowana.", kod="rr.juz_zaplacona")
    data_wystawienia = date.fromisoformat(data_wystawienia_txt)
    if data_zaplaty < data_wystawienia:
        raise NieprawidloweDaneError(
            f"Zapłata {data_zaplaty.isoformat()} jest przed wystawieniem faktury {numer} ({data_wystawienia.isoformat()}).",
            kod="rr.zaplata_przed_wystawieniem",
        )
    rolnik = _rolnik(conn, rolnik_id)
    rachunek_rolnika = rolnik[4]
    decyzja = dom.decyzja_odliczenia(
        zwiazane_z_dostawa=bool(zwiazane),
        forma=forma,
        rachunek_zaplaty=rachunek_zaplaty,
        rachunek_rolnika=rachunek_rolnika,
    )
    netto = Decimal(netto_txt)
    zwrot = Decimal(zwrot_txt)
    brutto = Decimal(brutto_txt)
    miesiac = data_zaplaty.strftime("%Y-%m")
    with operacja(conn, kontekst), transakcja(conn):
        wymagaj_przed_zakonczeniem(cfg, conn, data_zaplaty)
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
                      'poza_ksef', 'PL', NULL, NULL, NULL,
                      ?, ?, ?, ?,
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
                str(brutto),
                data_zaplaty.isoformat(),
                str(netto),
                str(zwrot),
                0 if decyzja.ma_prawo else 1,
                data_nabycia_txt,
                data_nabycia_txt,
            ),
        )
        faktura_zakupu_id = int(cursor.lastrowid or 0)
        ksiegowanie = kpir_model.zaksieguj_fakture_zakupu(conn, faktura_zakupu_id, miesiac=miesiac, kolumna_kosztu="12")
        if ksiegowanie is None:
            raise RuntimeError("Księgowanie faktury RR zwróciło brak wpisu. To błąd programu, nie danych.")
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
                data_zakupu, nr_ksef, off, bfk, dokument_zakupu, imp,
                prawo_do_odliczenia, srodek_trwaly, k_42, k_43
            ) VALUES (?, ?, ?, ?, ?, ?, NULL, 0, 1, 'VAT_RR', 0, ?, 0, ?, ?)
            """,
            (
                miesiac,
                faktura_zakupu_id,
                _identyfikator_dostawcy(rolnik),
                rolnik[0],
                numer,
                data_wystawienia.isoformat(),
                prawo,
                k42,
                k43,
            ),
        )
        rejestr_zakup_id = int(cursor_rejestr.lastrowid or 0)
        conn.execute(
            """
            UPDATE faktura_rr
               SET faktura_zakupu_id = ?, data_zaplaty = ?, forma_zaplaty = ?, rachunek_zaplaty = ?,
                   ma_prawo_odliczenia = ?, powod_odliczenia = ?
             WHERE id = ?
            """,
            (
                faktura_zakupu_id,
                data_zaplaty.isoformat(),
                forma,
                rachunek_zaplaty,
                1 if decyzja.ma_prawo else 0,
                decyzja.powod,
                faktura_rr_id,
            ),
        )
        if forma == "gotowka":
            # Gotówka nie przechodzi przez wyciąg, więc bez tego zapisu faktura wyglądałaby na nieopłaconą.
            uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
                conn,
                faktura_zakupu_id=faktura_zakupu_id,
                data=data_zaplaty,
                kwota_tekst=str(brutto),
                kontekst=kontekst,
            )
        eksport = eksportuj_po_zmianie(cfg, conn, data_zaplaty.year)
    return WynikZaplatyRR(
        faktura_rr_id=faktura_rr_id,
        faktura_zakupu_id=faktura_zakupu_id,
        numer=numer,
        ma_prawo_odliczenia=decyzja.ma_prawo,
        powod=decyzja.powod,
        okres_vat=miesiac,
        rejestr_zakup_id=rejestr_zakup_id,
        kpir_wpis_id=ksiegowanie.wpis_id,
        koszt_kpir=ksiegowanie.koszt_w_kpir,
        opis_kosztu=opis_kosztu_zakupu(ksiegowanie),
        eksport=eksport,
    )


def _identyfikator_dostawcy(rolnik: tuple[object, ...]) -> str:
    """Pole `NrDostawcy` w JPK_V7M(3) jest wymagane, a ta wersja schematu nie ma wariantu bez numeru.
    Rolnik z NIP-em podaje NIP, bez NIP-u PESEL, bo to jedyny numer, który go identyfikuje."""
    return str(rolnik[3] or rolnik[2])


def lista(conn: sqlite3.Connection, rok: int | None = None) -> list[WierszRR]:
    """Faktury RR, najnowsze pierwsze. Bez `rok` wszystkie lata."""
    sql = (
        "SELECT f.id, f.numer, r.nazwa, f.data_nabycia, f.data_wystawienia, f.wartosc_netto, "
        "f.kwota_zwrotu, f.wartosc_brutto, f.data_zaplaty, f.forma_zaplaty, f.ma_prawo_odliczenia, "
        "f.powod_odliczenia FROM faktura_rr f JOIN rolnik_ryczaltowy r ON r.id = f.rolnik_id"
    )
    parametry: tuple[object, ...] = ()
    if rok is not None:
        sql += " WHERE f.rok = ?"
        parametry = (rok,)
    sql += " ORDER BY f.data_wystawienia DESC, f.id DESC"
    wiersze = []
    for w in conn.execute(sql, parametry).fetchall():
        prawo = w[10]
        wiersze.append(
            WierszRR(
                id=int(w[0]),
                numer=str(w[1]),
                rolnik_nazwa=str(w[2]),
                data_nabycia=str(w[3]),
                data_wystawienia=str(w[4]),
                wartosc_netto=str(w[5]),
                kwota_zwrotu=str(w[6]),
                wartosc_brutto=str(w[7]),
                data_zaplaty=None if w[8] is None else str(w[8]),
                forma_zaplaty=None if w[9] is None else str(w[9]),
                ma_prawo_odliczenia=None if prawo is None else bool(prawo),
                powod_odliczenia=None if w[11] is None else str(w[11]),
            )
        )
    return wiersze


def pdf(cfg: Konfiguracja, conn: sqlite3.Connection, *, faktura_rr_id: int) -> Path:
    """Wydruk faktury RR do `20_BIEZACE/<rok>/vat-rr/`. Wydruk ma też zapłatę, gdy jest."""
    wiersz = conn.execute(
        "SELECT f.numer, f.rok, f.data_nabycia, f.data_wystawienia, f.produkt, f.jednostka, f.ilosc, "
        "f.cena_jednostkowa, f.wartosc_netto, f.stawka_zwrotu, f.kwota_zwrotu, f.wartosc_brutto, "
        "f.data_zaplaty, f.forma_zaplaty, f.rachunek_zaplaty, f.rolnik_id FROM faktura_rr f WHERE f.id = ?",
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
    dane = rr_pdf.DaneRR(
        numer=str(wiersz[0]),
        data_nabycia=str(wiersz[2]),
        data_wystawienia=str(wiersz[3]),
        nabywca_nazwa=cfg.firma_nazwa,
        nabywca_adres=cfg.firma_adres,
        nabywca_nip=cfg.firma_nip,
        dostawca_nazwa=str(rolnik[0]),
        dostawca_adres=str(rolnik[1]),
        dostawca_identyfikator=identyfikator,
        produkt=str(wiersz[4]),
        jednostka=str(wiersz[5]),
        ilosc=str(wiersz[6]),
        cena_jednostkowa=str(wiersz[7]),
        wartosc_netto=str(wiersz[8]),
        stawka_zwrotu=f"{(Decimal(str(wiersz[9])) * 100).normalize():f} %".replace(".", ","),
        kwota_zwrotu=str(wiersz[10]),
        wartosc_brutto=str(wiersz[11]),
        wartosc_brutto_slownie=kwota_slownie(brutto),
        zaplata=zaplata,
    )
    katalog = cfg.sciezka("biezace") / str(wiersz[1]) / "vat-rr"
    return rr_pdf.zbuduj_pdf(dane, katalog / f"{str(wiersz[0]).replace('/', '_')}.pdf")

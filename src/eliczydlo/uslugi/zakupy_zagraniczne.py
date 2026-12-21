"""Faktura zakupu spoza KSeF od zagranicznego usługodawcy (import usług):
dodanie faktury, koszt w KPiR w złotych i wpisy w rejestrze VAT po obu
stronach — JEDNA funkcja dla wiersza poleceń, okna i strony (reguła 4
`AGENTS.md`).

Wszystko dzieje się w jednej transakcji: koszt w księdze, wiersz zakupu
(K_42/K_43) i wiersz sprzedażowej strony importu (K_27/K_28 albo K_29/K_30)
powstają razem albo wcale. Koszt bez wpisu w rejestrze daje deklarację
niezgodną z księgą, a wpis w rejestrze bez kosztu — podatek naliczony bez
pokrycia w księdze. Odmowa walidacji (brak kursu, brak daty wykonania, miesiąc
zamknięty, brak remanentu) pada przed zapisem albo wycofuje cały zapis.

Prawo do odliczenia VAT z importu (pełne, pojazd 50 %, proporcja z art. 90, brak)
wybiera człowiek przy zapisie i zapisuje na fakturze; faktury sprzed migracji 0216 go
nie mają, więc ich JPK odmawia do chwili `ustaw_odliczenie`.

Dostępna tylko dla podmiotu prowadzącego KPiR (`wymagaj_ksiege_podatkowej`): tor ksiąg
handlowych nie ma jeszcze dekretu importu usług.

Ta sama funkcja obsługuje dostawę towaru od podatnika bez siedziby w Polsce, dla której
nabywca jest podatnikiem (art. 17 ust. 1 pkt 5, `towar_art17=True`). Wtedy faktura ma flagę
`art17_dostawa`, a rejestr dostaje K_31/K_32 po stronie sprzedaży i K_42/K_43 po stronie zakupu
(`rejestr_vat.towar_art17`)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import import_uslug
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import towar_art17
from eliczydlo.uslugi import prawo_odliczenia
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi.kpir import opis_kosztu_zakupu, wymagaj_ksiege_podatkowej, wymagaj_przed_zakonczeniem
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class WynikZakupuZagranicznego:
    faktura_zakupu_id: int
    kpir_wpis_id: int
    #: Wiersz strony sprzedażowej importu (K_27/K_28 albo K_29/K_30); `None`
    #: przy zwolnieniu u usługodawcy (art. 17 ust. 1k).
    rejestr_import_id: int | None
    #: Wiersz strony zakupowej (K_42/K_43); `None` przy zwolnieniu.
    rejestr_zakup_id: int | None
    #: Miesiąc księgi KPiR: miesiąc wystawienia, w którym ta ścieżka zawsze księguje.
    okres: str
    #: Miesiąc okresu VAT (dzień obowiązku podatkowego); `None` przy zwolnieniu.
    okres_vat: str | None
    #: Pola JPK_V7M, w które trafił import: 'K_29/K_30' albo 'K_27/K_28'; `None` przy zwolnieniu.
    pola_jpk: str | None
    netto_pln: Decimal
    #: Koszt zapisany w KPiR (netto w złotych, plus polski VAT sprzedawcy
    #: tylko przy wyborze użytkownika).
    koszt_pln: Decimal
    #: VAT należny z importu = VAT naliczony (K_30/K_28 = K_43); `None` przy zwolnieniu.
    podatek_import_pln: Decimal | None
    eksport: list[Path]
    #: Jedyny tekst o koszcie dla CLI, okna i strony (ten sam co przy KSeF).
    opis_kosztu: str
    #: Jedyny tekst o VAT importu dla CLI, okna i strony.
    opis_vat: str


def _opcjonalna_kwota(tekst: str | None) -> Decimal | None:
    if tekst is None or not tekst.strip():
        return None
    return parsuj_kwote(tekst)


def dzien_obowiazku(data_wykonania: str, data_wystawienia: str, data_zaplaty: str) -> date:
    """Dzień obowiązku podatkowego importu usług (wcześniejsza z dat wykonania
    i zapłaty). Kurs VAT bierze się z ostatniego dnia roboczego przed tym dniem;
    okno, strona i CLI pytają o kurs właśnie tym dniem."""
    return import_uslug.dzien_obowiazku(data_wykonania, data_wystawienia, data_zaplaty)


def _opis_vat(zakup: import_uslug.ZakupPozaKSeF, pola_jpk: str | None, podatek: Decimal | None) -> str:
    if not zakup.ma_import_vat:
        return (
            "Usługa zwolniona u usługodawcy (art. 17 ust. 1k ustawy o VAT): "
            "brak importu w JPK_V7M, brak K_27–K_30 i K_42/K_43."
        )
    if zakup.vat_do_odliczenia_pln is None:
        odliczenie = "bez prawa do odliczenia, K_43 pusty"
    else:
        odliczenie = f"do odliczenia {zakup.vat_do_odliczenia_pln} zł (K_43)"
    return (
        f"Import usług w rejestrze VAT za {zakup.data_obowiazku.strftime('%Y-%m')}: {pola_jpk}, "
        f"VAT należny = naliczony {podatek} zł, {odliczenie} (dzień obowiązku {zakup.data_obowiazku.isoformat()}, "
        f"kurs VAT {zakup.kurs_vat} z tabeli {zakup.tabela_vat})."
    )


def _prawo_importu(
    conn: sqlite3.Connection,
    odliczenie: str | None,
    data_wykonania: str,
    data_wystawienia: str,
    data_zaplaty: str,
    usluga_zwolniona: bool | None,
) -> tuple[rv.PrawoDoOdliczenia | None, Decimal | None]:
    """Prawo i proporcja importu. Usługa zwolniona nie ma VAT do odliczenia, więc wybór byłby
    zbędny i jest odmową; przy VAT wybór jest wymagany, a proporcja z art. 90 liczy się z roku
    obowiązku podatkowego."""
    if usluga_zwolniona is True:
        if odliczenie is not None:
            raise NieprawidloweDaneError(
                "Usługa zwolniona u usługodawcy nie ma importu VAT, więc prawo do odliczenia jest zbędne. Usuń je.",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
        return None, None
    rok = dzien_obowiazku(data_wykonania, data_wystawienia, data_zaplaty).year
    return prawo_odliczenia.prawo_do_odliczenia(conn, odliczenie, rok)


def ustaw_odliczenie(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    odliczenie: str | None,
) -> None:
    """Prawo do odliczenia importu usług dla faktury zapisanej bez niego (sprzed migracji 0216)
    albo jego zmiana. Ta sama funkcja dla CLI, okna i strony (reguła 4 `AGENTS.md`).

    Rok do proporcji z art. 90 to rok obowiązku podatkowego. Faktura sprzed migracji 0144 go nie ma,
    więc bierze się okres jej wiersza w rejestrze VAT: miesiąc, w którym import wykazano w JPK.
    Brak obu to odmowa, bo program nie zgaduje roku."""
    with operacja(conn, kontekst):
        czy_art17 = conn.execute(
            "SELECT art17_dostawa FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if czy_art17 is not None and czy_art17[0] == 1:
            # Zmiana po zapisie ruszyłaby K_43, a K_32 po stronie sprzedaży zostałaby stara.
            raise NieprawidloweDaneError(
                "Prawo do odliczenia dostawy z art. 17 ust. 1 pkt 5 wybiera się przy zapisie faktury. "
                "Po zapisie program go nie zmienia.",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
        wiersz = conn.execute(
            "SELECT data_obowiazku FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()
        okres_wiersza = conn.execute(
            "SELECT okres FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if wiersz is not None and wiersz[0] is not None:
            rok = date.fromisoformat(wiersz[0]).year
        elif okres_wiersza is not None:
            rok = int(okres_wiersza[0][:4])
        else:
            raise NieprawidloweDaneError(
                f"Brak faktury zakupu id={faktura_zakupu_id} z obowiązkiem podatkowym VAT.",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
        prawo, proporcja = prawo_odliczenia.prawo_do_odliczenia(conn, odliczenie, rok)
        import_uslug.ustaw_odliczenie(
            conn, faktura_zakupu_id=faktura_zakupu_id, prawo_do_odliczenia=prawo, proporcja=proporcja
        )


_KOD_ART17 = "rejestr_vat.zakup_towaru_art17"


def _wymagaj_czynnego_vat(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date) -> None:
    """Program prowadzi zakup z art. 17 ust. 1 pkt 5 tylko dla nabywcy czynnego (rozliczenie w rejestrze VAT).
    Ustawa nie zawęża jednak pkt 5 lit. b do czynnych: obejmuje każdego podatnika z siedzibą w kraju,
    także zwolnionego (art. 113). Taki nabywca ma podatek należny, którego program nie deklaruje, więc
    odmawia z prawdziwym powodem. Status z kartoteki na dzień obowiązku (`podatki.profil`)."""
    status = podatki_profil.status_vat_biezacy(cfg, conn, dzien)
    if status != "czynny":
        raise NieprawidloweDaneError(
            f"Nabywca ma status {status} na {dzien.isoformat()}. Art. 17 ust. 1 pkt 5 lit. b ustawy o VAT obejmuje "
            "również podatnika zwolnionego z siedzibą w kraju, więc podatek z tej dostawy jest należny i nie "
            "wynika z zakupu. Program nie prowadzi VAT-9M: rozlicz go poza programem w deklaracji VAT-9M do 25. "
            "dnia następnego miesiąca (art. 99 ust. 9 ustawy o VAT). Nie zapisuj tej dostawy jako zwykłego zakupu.",
            kod=_KOD_ART17,
        )


def _opis_vat_art17(zakup: towar_art17.ZakupTowaruArt17) -> str:
    if zakup.vat_do_odliczenia_pln is None:
        odliczenie = "bez prawa do odliczenia, K_43 pusty"
    else:
        odliczenie = f"do odliczenia {zakup.vat_do_odliczenia_pln} zł (K_43)"
    return (
        f"Dostawa towaru z art. 17 ust. 1 pkt 5 w rejestrze VAT za {zakup.data_obowiazku.strftime('%Y-%m')}: "
        f"K_31/K_32, VAT należny {zakup.podatek_pln} zł ({zakup.stawka}%), {odliczenie} "
        f"(dzień obowiązku {zakup.data_obowiazku.isoformat()})."
    )


def _dodaj_towar_art17(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_faktury: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_wystawienia: str,
    data_wykonania: str,
    data_zaplaty: str,
    waluta: str,
    kwota_netto: str,
    kwota_vat: str | None,
    kurs_nbp: str | None,
    tabela_nbp: str | None,
    kurs_vat: str | None,
    tabela_vat: str | None,
    usluga_zwolniona: bool | None,
    vat_do_kosztow: bool | None,
    opis: str | None,
    kolumna_kosztu: str,
    srodek_trwaly: bool,
    odliczenie: str | None,
    stawka_vat: str | None,
    oswiadczenie_art17: bool | None,
) -> WynikZakupuZagranicznego:
    """Dostawa towaru z art. 17 ust. 1 pkt 5 jako faktura spoza KSeF: koszt w KPiR i wpisy po obu
    stronach rejestru w jednej transakcji, tak jak przy imporcie usług. Pola usługowe (zwolnienie
    u dostawcy, obcy VAT do kosztów) są odmową, a nie cichą zmianą znaczenia."""
    rok = towar_art17.dzien_obowiazku(data_wykonania, data_zaplaty).year
    if rok >= 2027:
        # Od 1.01.2027 art. 17 ust. 1k wyłącza pkt 4 i 5 dla dostawy zwolnionej u dostawcy (art. 43 ust. 1,
        # art. 113a ust. 1), więc odpowiedź jest konieczna: bez niej program nie wie, czy dostawa jest objęta.
        if usluga_zwolniona is None:
            raise NieprawidloweDaneError(
                "Od 1.01.2027 podaj, czy dostawca zastosował zwolnienie (art. 43 ust. 1 albo art. 113a ust. 1 "
                "ustawy o VAT). Od tej odpowiedzi zależy, czy dostawa jest objęta art. 17 ust. 1 pkt 5 (ust. 1k).",
                kod=_KOD_ART17,
            )
        if usluga_zwolniona:
            raise NieprawidloweDaneError(
                "Dostawa zwolniona u dostawcy (art. 43 ust. 1 albo art. 113a ust. 1): art. 17 ust. 1 pkt 5 się "
                "nie stosuje (ust. 1k). Nie zapisuj jej jako zakupu z odwrotnym obciążeniem.",
                kod=_KOD_ART17,
            )
    elif usluga_zwolniona is not None:
        raise NieprawidloweDaneError(
            "Przed 1.01.2027 zwolnienie u dostawcy nie wyłącza art. 17 ust. 1 pkt 5 (ust. 1k jeszcze nie działa). "
            "Zostaw pole puste.",
            kod=_KOD_ART17,
        )
    if vat_do_kosztow is not None:
        raise NieprawidloweDaneError(
            "Wliczenie obcego VAT do kosztów dotyczy importu usług. Przy dostawie towaru faktura nie ma VAT, "
            "więc pole zostaw puste.",
            kod=_KOD_ART17,
        )
    prawo, proporcja = prawo_odliczenia.prawo_do_odliczenia(conn, odliczenie, rok)
    zakup = towar_art17.przygotuj(
        numer_faktury=numer_faktury,
        nazwa_dostawcy=nazwa_dostawcy,
        kraj_dostawcy=kraj_dostawcy,
        nr_vat_dostawcy=nr_vat_dostawcy,
        data_wystawienia=data_wystawienia,
        data_dostawy=data_wykonania,
        data_zaplaty=data_zaplaty,
        waluta=waluta,
        kwota_netto=parsuj_kwote(kwota_netto),
        kwota_vat_obcego=_opcjonalna_kwota(kwota_vat) or Decimal("0"),
        stawka=stawka_vat,
        oswiadczenie=oswiadczenie_art17,
        kurs=_opcjonalna_kwota(kurs_nbp),
        tabela_nbp=tabela_nbp,
        kurs_vat=_opcjonalna_kwota(kurs_vat),
        tabela_vat=tabela_vat,
        opis=opis,
        prawo_do_odliczenia=prawo,
        proporcja_odliczenia=proporcja,
    )
    _wymagaj_czynnego_vat(cfg, conn, zakup.data_obowiazku)
    wymagaj_przed_zakonczeniem(cfg, conn, zakup.data_wystawienia)
    okres = zakup.data_wystawienia.strftime("%Y-%m")

    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura_id = towar_art17.zapisz_fakture(conn, zakup, nabywca_nip=cfg.firma_nip)
            ksiegowanie = kpir_model.zaksieguj_fakture_zakupu(
                conn,
                faktura_id,
                miesiac=okres,
                kolumna_kosztu=kolumna_kosztu,
                srodek_trwaly=srodek_trwaly,
                vat_nieodliczony=zakup.vat_nieodliczony_pln,
            )
            if ksiegowanie is None:
                raise RuntimeError(
                    "Księgowanie faktury spoza KSeF zwróciło brak wpisu — to błąd programu, "
                    "nie danych."
                )
            sprzedaz_id, zakup_id = towar_art17.zasilanie(conn, faktura_id, srodek_trwaly=srodek_trwaly)
        lata = sorted({zakup.data_wystawienia.year, zakup.data_obowiazku.year})
        eksport = [sciezka for rok_eksportu in lata for sciezka in eksportuj_po_zmianie(cfg, conn, rok_eksportu)]

    return WynikZakupuZagranicznego(
        faktura_zakupu_id=faktura_id,
        kpir_wpis_id=ksiegowanie.wpis_id,
        rejestr_import_id=sprzedaz_id,
        rejestr_zakup_id=zakup_id,
        okres=okres,
        okres_vat=zakup.data_obowiazku.strftime("%Y-%m"),
        pola_jpk="K_31/K_32",
        netto_pln=zakup.netto_pln,
        koszt_pln=ksiegowanie.koszt_w_kpir,
        podatek_import_pln=zakup.podatek_pln,
        eksport=eksport,
        opis_kosztu=opis_kosztu_zakupu(ksiegowanie),
        opis_vat=_opis_vat_art17(zakup),
    )


def dodaj_i_zaksieguj_zakup_zagraniczny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_faktury: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_wystawienia: str,
    data_wykonania: str,
    data_zaplaty: str,
    waluta: str,
    kwota_netto: str,
    kwota_vat: str | None = None,
    kurs_nbp: str | None = None,
    tabela_nbp: str | None = None,
    kurs_vat: str | None = None,
    tabela_vat: str | None = None,
    usluga_zwolniona: bool | None = None,
    vat_do_kosztow: bool | None = None,
    opis: str | None = None,
    kolumna_kosztu: str = "15",
    srodek_trwaly: bool = False,
    odliczenie: str | None = None,
    towar_art17: bool = False,
    stawka_vat: str | None = None,
    oswiadczenie_art17: bool | None = None,
) -> WynikZakupuZagranicznego:
    """Dodaje fakturę zakupu spoza KSeF i księguje ją (KPiR + rejestr VAT).

    `towar_art17=True`: dostawa towaru od podatnika bez siedziby w Polsce, dla której nabywca
    rozlicza VAT (art. 17 ust. 1 pkt 5). Wtedy `stawka_vat` (23, 8 albo 5) i `oswiadczenie_art17`
    (`True` po złożeniu oświadczenia dostawcy) są wymagane, `usluga_zwolniona` i `vat_do_kosztow`
    zostają puste, a `kwota_vat` to 0 albo puste.

    Kwoty i kursy przychodzą jako napisy z formularza (przecinek albo kropka);
    `core.kwoty.parsuj_kwote` jest jedynym parserem, więc okno, strona i CLI
    czytają je tak samo. `kwota_netto` to netto z faktury w jej walucie,
    `kwota_vat` — polski VAT wykazany przez zagranicznego sprzedawcę (puste
    albo 0, gdy go nie ma), `vat_do_kosztow` — wybór użytkownika co do
    wliczenia tego VAT do kosztów PIT (wymagany, gdy VAT większy od zera).

    Dwa kursy: `kurs_nbp` to kurs kosztu PIT z dnia roboczego przed datą
    wystawienia (KPiR). `kurs_vat` to kurs VAT z dnia roboczego przed dniem
    obowiązku podatkowego (wcześniejsza z dat `data_wykonania` i `data_zaplaty`).
    Miesiąc KPiR wynika z daty wystawienia, okres VAT z dnia obowiązku.
    `usluga_zwolniona`: od 1.01.2027 obowiązkowe (art. 17 ust. 1k), wcześniej
    musi być puste. `odliczenie`: prawo do odliczenia VAT z importu (`pelne`,
    `pojazd-50`, `proporcja-art90`, `brak`); wymagane, gdy import ma VAT, i zbędne
    przy usłudze zwolnionej.

    Odmowy: `rejestr_vat.zakup_poza_ksef` (dane faktury),
    `rejestr_vat.import_uslug_odliczenie` (prawo do odliczenia),
    `KpirError` (kody `kpir.miesiac_zamkniety`, `kpir.remanent_wymagany`),
    `NieprawidloweDaneError` (kod `kwoty.nieprawidlowa_kwota`), `KonfiguracjaError`."""
    wymagaj_ksiege_podatkowej(cfg)
    if towar_art17:
        return _dodaj_towar_art17(
            cfg,
            conn,
            kontekst=kontekst,
            numer_faktury=numer_faktury,
            nazwa_dostawcy=nazwa_dostawcy,
            kraj_dostawcy=kraj_dostawcy,
            nr_vat_dostawcy=nr_vat_dostawcy,
            data_wystawienia=data_wystawienia,
            data_wykonania=data_wykonania,
            data_zaplaty=data_zaplaty,
            waluta=waluta,
            kwota_netto=kwota_netto,
            kwota_vat=kwota_vat,
            kurs_nbp=kurs_nbp,
            tabela_nbp=tabela_nbp,
            kurs_vat=kurs_vat,
            tabela_vat=tabela_vat,
            usluga_zwolniona=usluga_zwolniona,
            vat_do_kosztow=vat_do_kosztow,
            opis=opis,
            kolumna_kosztu=kolumna_kosztu,
            srodek_trwaly=srodek_trwaly,
            odliczenie=odliczenie,
            stawka_vat=stawka_vat,
            oswiadczenie_art17=oswiadczenie_art17,
        )
    netto = parsuj_kwote(kwota_netto)
    vat = _opcjonalna_kwota(kwota_vat) or Decimal("0")
    kurs = _opcjonalna_kwota(kurs_nbp)
    kurs_v = _opcjonalna_kwota(kurs_vat)
    prawo, proporcja = _prawo_importu(conn, odliczenie, data_wykonania, data_wystawienia, data_zaplaty, usluga_zwolniona)

    zakup = import_uslug.przygotuj(
        numer_faktury=numer_faktury,
        nazwa_dostawcy=nazwa_dostawcy,
        kraj_dostawcy=kraj_dostawcy,
        nr_vat_dostawcy=nr_vat_dostawcy,
        data_wystawienia=data_wystawienia,
        data_wykonania=data_wykonania,
        data_zaplaty=data_zaplaty,
        waluta=waluta,
        kwota_netto=netto,
        kwota_vat_obcego=vat,
        kurs=kurs,
        tabela_nbp=tabela_nbp,
        kurs_vat=kurs_v,
        tabela_vat=tabela_vat,
        usluga_zwolniona=usluga_zwolniona,
        vat_obcy_do_kosztow=vat_do_kosztow,
        opis=opis,
        prawo_do_odliczenia=prawo,
        proporcja_odliczenia=proporcja,
    )
    wymagaj_przed_zakonczeniem(cfg, conn, zakup.data_wystawienia)
    okres = zakup.data_wystawienia.strftime("%Y-%m")

    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura_id = import_uslug.zapisz_fakture(conn, zakup, nabywca_nip=cfg.firma_nip)
            ksiegowanie = kpir_model.zaksieguj_fakture_zakupu(
                conn,
                faktura_id,
                miesiac=okres,
                kolumna_kosztu=kolumna_kosztu,
                srodek_trwaly=srodek_trwaly,
            )
            if ksiegowanie is None:
                raise RuntimeError(
                    "Księgowanie faktury spoza KSeF zwróciło brak wpisu — to błąd programu, "
                    "nie danych."
                )
            rejestr_import_id, rejestr_zakup_id = import_uslug.zasilanie_import_uslug(
                conn, faktura_id, srodek_trwaly=srodek_trwaly
            )
        # Eksport obejmuje rok wystawienia (KPiR) i rok obowiązku (VAT), gdy różnią się.
        lata = sorted({zakup.data_wystawienia.year, zakup.data_obowiazku.year})
        eksport = [sciezka for rok in lata for sciezka in eksportuj_po_zmianie(cfg, conn, rok)]

    pola_jpk: str | None = None
    if zakup.ma_import_vat:
        pola_jpk = "K_29/K_30" if zakup.dostawca.z_ue else "K_27/K_28"
    return WynikZakupuZagranicznego(
        faktura_zakupu_id=faktura_id,
        kpir_wpis_id=ksiegowanie.wpis_id,
        rejestr_import_id=rejestr_import_id,
        rejestr_zakup_id=rejestr_zakup_id,
        okres=okres,
        okres_vat=zakup.data_obowiazku.strftime("%Y-%m") if zakup.ma_import_vat else None,
        pola_jpk=pola_jpk,
        netto_pln=zakup.netto_pln,
        koszt_pln=zakup.koszt_pln,
        podatek_import_pln=zakup.podatek_import_pln,
        eksport=eksport,
        opis_kosztu=opis_kosztu_zakupu(ksiegowanie),
        opis_vat=_opis_vat(zakup, pola_jpk, zakup.podatek_import_pln),
    )

"""SQL ewidencji środków trwałych KPiR: kartoteka, stawki, ulepszenia, odpisy i różnice kursowe.

Zapis to zwykły `INSERT`, a reguły pilnują wyzwalacze z `klasy.py`. Sumy biorą wiersze z `sql_czynne`.
Decyzje (stawka, ulepszenie, składnik po roku) nie mają `sql_czynne`, więc czynny wiersz to ten, którego
nie cofnął inny wiersz. Ta sama reguła stoi w wyzwalaczu `klucz_czynny`, więc odczyt i baza nie rozjadą się.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from eliczydlo.moduly.kpir.dane_srodki import (
    KategoriaSamochodu,
    MetodaAmortyzacji,
    OpisSkladnika,
    PodzialSezonu,
    RodzajPodwyzszenia,
    RodzajStawki,
    RodzajWEwidencji,
    RodzajWnip,
    RytmOdpisow,
    SposobNabycia,
    SposobPowstania,
    SrodekTrwaly,
    Ulepszenie,
    WierszOdpisu,
    WymiarOdpisu,
    ZmianaStawki,
)
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.okres import Okres


def _wiersze(
    conn: sqlite3.Connection, sql: str, parametry: tuple[int | str, ...] = ()
) -> list[sqlite3.Row]:
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    return kursor.execute(sql, parametry).fetchall()


def _numer(kursor: sqlite3.Cursor, tabela: str) -> int:
    if kursor.lastrowid is None:
        raise RuntimeError(f"Wstawienie do {tabela} nie zwróciło numeru wiersza.")
    return kursor.lastrowid


def _nazwa(wartosc: StrEnum | None) -> str | None:
    return None if wartosc is None else wartosc.value


def _enum[E: StrEnum](typ: type[E], wartosc: str | None) -> E | None:
    return None if wartosc is None else typ(wartosc)


def _tak_nie(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)


def _tak(wartosc: int | None) -> bool | None:
    return None if wartosc is None else wartosc == 1


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _grosze(kwota: Decimal | None) -> int | None:
    return None if kwota is None else na_grosze(kwota)


def _kwota(grosze: int | None) -> Decimal | None:
    return None if grosze is None else z_groszy(grosze)


def _czynna_decyzja(tabela: str) -> str:
    # Cofnięcie to osobny wiersz z `cofa_id`, więc czynna decyzja nie ma cofnięcia.
    return f"a.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM {tabela} AS c WHERE c.cofa_id = a.id)"


def _czynny_zapis(tabela: str) -> str:
    # Storno odwraca zapis, więc zapis czynny nie jest stornem i nic go nie odwraca.
    return (
        "a.rodzaj_zapisu <> 'storno' "
        f"AND NOT EXISTS (SELECT 1 FROM {tabela} AS c WHERE c.koryguje_id = a.id AND c.rodzaj_zapisu = 'storno')"
    )


def _srodek(w: sqlite3.Row) -> SrodekTrwaly:
    return SrodekTrwaly(
        id=w["id"],
        nazwa=w["nazwa"],
        numer_inwentarzowy=w["numer_inwentarzowy"],
        rodzaj=RodzajWEwidencji(w["rodzaj"]),
        rodzaj_wnip=_enum(RodzajWnip, w["rodzaj_wnip"]),
        sposob_powstania_firmy=_enum(SposobPowstania, w["sposob_powstania_firmy"]),
        symbol_kst=w["symbol_kst"],
        kod_wykazu=w["kod_wykazu"],
        samochod_osobowy=_tak(w["samochod_osobowy"]),
        kategoria_samochodu=_enum(KategoriaSamochodu, w["kategoria_samochodu"]),
        oddawany_w_najem=_tak(w["oddawany_w_najem"]),
        wlasny_lub_uprawniony=_tak(w["wlasny_lub_uprawniony"]) is True,
        kompletny=_tak(w["kompletny"]) is True,
        zrodlo_kapitalowe=_tak(w["zrodlo_kapitalowe"]),
        sposob_nabycia=_enum(SposobNabycia, w["sposob_nabycia"]),
        data_nabycia=_data(w["data_nabycia"]),
        data_przyjecia=date.fromisoformat(w["data_przyjecia"]),
        data_wprowadzenia=date.fromisoformat(w["data_wprowadzenia"]),
        dokument=w["dokument"],
        rodzaj_dokumentu=w["rodzaj_dokumentu"],
        wartosc_poczatkowa=z_groszy(w["wartosc_poczatkowa_gr"]),
        metoda=MetodaAmortyzacji(w["metoda"]),
        rodzaj_stawki=_enum(RodzajStawki, w["rodzaj_stawki"]),
        stawka=Decimal(w["stawka"]),
        wspolczynnik=Decimal(w["wspolczynnik"]),
        rytm=RytmOdpisow(w["rytm"]),
        sezon_od=w["sezon_od"],
        sezon_do=w["sezon_do"],
        podzial_sezonu=_enum(PodzialSezonu, w["podzial_sezonu"]),
        uzywany_ulepszony=_tak(w["uzywany_ulepszony"]),
        odpisy_przed=z_groszy(w["odpisy_przed_gr"]),
        odpisy_przed_do=_data(w["odpisy_przed_do"]),
        odpisy_przed_bilansowe=_kwota(w["odpisy_przed_bilansowe_gr"]),
        czesc_sfinansowana=z_groszy(w["czesc_sfinansowana_gr"]),
        faktura_zakupu_id=w["faktura_zakupu_id"],
        z_dawnej_ewidencji=_tak(w["z_dawnej_ewidencji"]) is True,
        opis_skladnika=OpisSkladnika(
            opis=w["opis"],
            lokalizacja=w["lokalizacja"],
            miejsce_uzytkowania=w["miejsce_uzytkowania"],
            osoba_odpowiedzialna=w["osoba_odpowiedzialna"],
            stan_techniczny=w["stan_techniczny"],
            numer_rejestracyjny=w["numer_rejestracyjny"],
            numer_vin=w["numer_vin"],
            emisja_co2=w["emisja_co2"],
            naped=w["naped"],
        ),
    )


def wstaw_srodek(conn: sqlite3.Connection, srodek: SrodekTrwaly, teraz: datetime) -> int:
    """Dopisuje środek do kartoteki i zwraca jego numer. Numer inwentarzowy, jeśli jest, musi być unikalny."""
    opis = srodek.opis_skladnika
    wartosci: dict[str, int | str | None] = {
        "nazwa": srodek.nazwa,
        "numer_inwentarzowy": srodek.numer_inwentarzowy,
        "rodzaj": srodek.rodzaj.value,
        "rodzaj_wnip": _nazwa(srodek.rodzaj_wnip),
        "sposob_powstania_firmy": _nazwa(srodek.sposob_powstania_firmy),
        "symbol_kst": srodek.symbol_kst,
        "kod_wykazu": srodek.kod_wykazu,
        "samochod_osobowy": _tak_nie(srodek.samochod_osobowy),
        "kategoria_samochodu": _nazwa(srodek.kategoria_samochodu),
        "oddawany_w_najem": _tak_nie(srodek.oddawany_w_najem),
        "wlasny_lub_uprawniony": int(srodek.wlasny_lub_uprawniony),
        "kompletny": int(srodek.kompletny),
        "zrodlo_kapitalowe": _tak_nie(srodek.zrodlo_kapitalowe),
        "sposob_nabycia": _nazwa(srodek.sposob_nabycia),
        "data_nabycia": None if srodek.data_nabycia is None else srodek.data_nabycia.isoformat(),
        "data_przyjecia": srodek.data_przyjecia.isoformat(),
        "data_wprowadzenia": srodek.data_wprowadzenia.isoformat(),
        "dokument": srodek.dokument,
        "rodzaj_dokumentu": srodek.rodzaj_dokumentu,
        "wartosc_poczatkowa_gr": na_grosze(srodek.wartosc_poczatkowa),
        "metoda": srodek.metoda.value,
        "rodzaj_stawki": _nazwa(srodek.rodzaj_stawki),
        "stawka": str(srodek.stawka),
        "wspolczynnik": str(srodek.wspolczynnik),
        "rytm": srodek.rytm.value,
        "sezon_od": srodek.sezon_od,
        "sezon_do": srodek.sezon_do,
        "podzial_sezonu": _nazwa(srodek.podzial_sezonu),
        "uzywany_ulepszony": _tak_nie(srodek.uzywany_ulepszony),
        "odpisy_przed_gr": na_grosze(srodek.odpisy_przed),
        "odpisy_przed_do": None if srodek.odpisy_przed_do is None else srodek.odpisy_przed_do.isoformat(),
        "odpisy_przed_bilansowe_gr": _grosze(srodek.odpisy_przed_bilansowe),
        "czesc_sfinansowana_gr": na_grosze(srodek.czesc_sfinansowana),
        "faktura_zakupu_id": srodek.faktura_zakupu_id,
        "z_dawnej_ewidencji": int(srodek.z_dawnej_ewidencji),
        "opis": opis.opis,
        "lokalizacja": opis.lokalizacja,
        "miejsce_uzytkowania": opis.miejsce_uzytkowania,
        "osoba_odpowiedzialna": opis.osoba_odpowiedzialna,
        "stan_techniczny": opis.stan_techniczny,
        "numer_rejestracyjny": opis.numer_rejestracyjny,
        "numer_vin": opis.numer_vin,
        "emisja_co2": opis.emisja_co2,
        "naped": opis.naped,
        "utworzono": chwila_utc(teraz),
    }
    kolumny = ", ".join(wartosci)
    znaki = ", ".join("?" for _ in wartosci)
    kursor = conn.execute(
        f"INSERT INTO srodek_trwaly ({kolumny}) VALUES ({znaki})", tuple(wartosci.values())
    )
    return _numer(kursor, "srodek_trwaly")


def wczytaj_srodek(conn: sqlite3.Connection, srodek_id: int) -> SrodekTrwaly | None:
    """Środek o tym numerze albo None. Wycofany środek też wraca, bo kartoteka go zachowuje."""
    wiersze = _wiersze(conn, "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_id,))
    return None if not wiersze else _srodek(wiersze[0])


def wczytaj_srodki(conn: sqlite3.Connection) -> tuple[SrodekTrwaly, ...]:
    """Cała kartoteka w kolejności numerów, z wycofanymi środkami."""
    return tuple(_srodek(w) for w in _wiersze(conn, "SELECT * FROM srodek_trwaly ORDER BY id"))


def wstaw_stawke(
    conn: sqlite3.Connection,
    srodek_id: int,
    zmiana: ZmianaStawki,
    *,
    dzien_decyzji: date,
    powod: str,
    teraz: datetime,
) -> int:
    """Dopisuje stawkę obowiązującą od `zmiana.od`. Druga czynna stawka na ten miesiąc odrzuca baza."""
    kursor = conn.execute(
        "INSERT INTO srodek_trwaly_stawka (srodek_trwaly_id, od, stawka, wspolczynnik, podwyzszenie, "
        "dzien_decyzji, powod, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            srodek_id,
            zmiana.od.isoformat(),
            str(zmiana.stawka),
            str(zmiana.wspolczynnik),
            _nazwa(zmiana.podwyzszenie),
            dzien_decyzji.isoformat(),
            powod,
            chwila_utc(teraz),
        ),
    )
    return _numer(kursor, "srodek_trwaly_stawka")


def stawki(conn: sqlite3.Connection, srodek_id: int) -> tuple[ZmianaStawki, ...]:
    """Czynne stawki środka w kolejności daty obowiązywania."""
    wiersze = _wiersze(
        conn,
        "SELECT a.od, a.stawka, a.wspolczynnik, a.podwyzszenie FROM srodek_trwaly_stawka AS a "
        f"WHERE a.srodek_trwaly_id = ? AND {_czynna_decyzja('srodek_trwaly_stawka')} ORDER BY a.od",
        (srodek_id,),
    )
    return tuple(
        ZmianaStawki(
            od=date.fromisoformat(w["od"]),
            stawka=Decimal(w["stawka"]),
            wspolczynnik=Decimal(w["wspolczynnik"]),
            podwyzszenie=_enum(RodzajPodwyzszenia, w["podwyzszenie"]),
        )
        for w in wiersze
    )


def wstaw_ulepszenie(
    conn: sqlite3.Connection, srodek_id: int, ulepszenie: Ulepszenie, *, opis: str, teraz: datetime
) -> int:
    """Dopisuje ulepszenie środka. Część w tym ulepszeniu nie wchodzi do żadnej sumy."""
    kursor = conn.execute(
        "INSERT INTO srodek_trwaly_ulepszenie (srodek_trwaly_id, data, kwota_gr, w_tym_czesci_gr, opis, "
        "utworzono) VALUES (?, ?, ?, ?, ?, ?)",
        (
            srodek_id,
            ulepszenie.data.isoformat(),
            na_grosze(ulepszenie.kwota),
            na_grosze(ulepszenie.w_tym_czesci),
            opis,
            chwila_utc(teraz),
        ),
    )
    return _numer(kursor, "srodek_trwaly_ulepszenie")


def ulepszenia(conn: sqlite3.Connection, srodek_id: int) -> tuple[Ulepszenie, ...]:
    """Czynne ulepszenia środka w kolejności dnia oddania."""
    wiersze = _wiersze(
        conn,
        "SELECT a.data, a.kwota_gr, a.w_tym_czesci_gr FROM srodek_trwaly_ulepszenie AS a "
        f"WHERE a.srodek_trwaly_id = ? AND {_czynna_decyzja('srodek_trwaly_ulepszenie')} ORDER BY a.data, a.id",
        (srodek_id,),
    )
    return tuple(
        Ulepszenie(
            data=date.fromisoformat(w["data"]),
            kwota=z_groszy(w["kwota_gr"]),
            w_tym_czesci=z_groszy(w["w_tym_czesci_gr"]),
        )
        for w in wiersze
    )


def odpisy(conn: sqlite3.Connection, srodek_id: int, wymiar: WymiarOdpisu) -> tuple[WierszOdpisu, ...]:
    """Czynne odpisy środka w jednym wymiarze. Para odpis i jego storno nie wraca."""
    wiersze = _wiersze(
        conn,
        "SELECT a.id, a.od, a.\"do\", a.kwota_gr, a.w_tym_nkup_gr, a.kpir_wpis_id "
        "FROM odpis_amortyzacyjny AS a "
        f"WHERE a.srodek_trwaly_id = ? AND a.wymiar = ? AND {_czynny_zapis('odpis_amortyzacyjny')} "
        "ORDER BY a.od, a.id",
        (srodek_id, wymiar.value),
    )
    return tuple(
        WierszOdpisu(
            id=w["id"],
            srodek_id=srodek_id,
            wymiar=wymiar,
            okres=Okres(date.fromisoformat(w["od"]), date.fromisoformat(w["do"])),
            kwota=z_groszy(w["kwota_gr"]),
            nkup=z_groszy(w["w_tym_nkup_gr"]),
            kpir_wpis_id=w["kpir_wpis_id"],
        )
        for w in wiersze
    )


def suma_odpisow(conn: sqlite3.Connection, srodek_id: int, wymiar: WymiarOdpisu, dzien: date) -> Decimal:
    """Suma odpisów, których okres skończył się do `dzien` włącznie. Storno zeruje parę, więc liczy się każdy wiersz."""
    (suma,) = conn.execute(
        "SELECT COALESCE(SUM(o.kwota_gr), 0) "
        f"FROM {sql_czynne('odpis_amortyzacyjny')} AS o "
        'WHERE o.srodek_trwaly_id = ? AND o.wymiar = ? AND o."do" <= ?',
        (srodek_id, wymiar.value, dzien.isoformat()),
    ).fetchone()
    return z_groszy(int(suma))


def roznice_faktury(conn: sqlite3.Connection, faktura_zakupu_id: int) -> tuple[tuple[int, Decimal], ...]:
    """Czynne różnice kursowe tej faktury, które zmieniają wartość środka, jako (numer wiersza, kwota ze znakiem)."""
    wiersze = _wiersze(
        conn,
        "SELECT a.id, a.kwota_gr FROM roznica_kursowa AS a "
        f"WHERE a.faktura_zakupu_id = ? AND a.do_wartosci_srodka = 1 AND {_czynny_zapis('roznica_kursowa')} "
        "ORDER BY a.id",
        (faktura_zakupu_id,),
    )
    return tuple((w["id"], z_groszy(w["kwota_gr"])) for w in wiersze)


def roznice_srodka(conn: sqlite3.Connection, srodek_id: int) -> tuple[tuple[int, Decimal], ...]:
    """Czynne różnice kursowe, które zmieniają wartość tego środka, jako (numer wiersza, kwota ze znakiem)."""
    wiersze = _wiersze(
        conn,
        "SELECT a.id, a.kwota_gr FROM roznica_kursowa AS a "
        f"WHERE a.srodek_trwaly_id = ? AND {_czynny_zapis('roznica_kursowa')} ORDER BY a.id",
        (srodek_id,),
    )
    return tuple((w["id"], z_groszy(w["kwota_gr"])) for w in wiersze)

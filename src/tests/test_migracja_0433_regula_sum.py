"""Migracja 0433: `regula_sum = 1` dostają tylko dokumenty sprzed migracji, których kwoty bieżąca reguła liczy
inaczej: ROZ, KOR_ROZ i sprzedaż OSS ze stawką państwa konsumenta. Pozostałe faktury zostają z 0, więc
`sprawdz_odtworzenie` dalej porównuje ich bajty."""

from __future__ import annotations

import shutil

from eliczydlo.core import db


def _faktura(conn, numer: str, seria: str, *, koryguje: int | None = None, sciezka_xml: str | None = "f.xml") -> int:
    nr = int(numer.rsplit("/", 1)[1])
    cur = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, status, seria, koryguje_fakture_id, typ_korekty, "
        "sciezka_xml) VALUES (?, 2026, ?, 'przyjeta', ?, ?, ?, ?)",
        (numer, nr, seria, koryguje, None if koryguje is None else 2, sciezka_xml),
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


def _pozycja(conn, faktura_id: int, *, oss_stawka: str | None = None) -> None:
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, "
        "stawka_vat, kwota_vat, wartosc_brutto, oss_rodzaj, oss_stawka_panstwa, oss_zrodlo_stawki) "
        "VALUES (?, 1, 'Usługa', '1', 'szt.', '100.00', '100.00', ?, '0.00', '100.00', ?, ?, ?)",
        (
            faktura_id,
            "23" if oss_stawka is None else "np I",
            None if oss_stawka is None else "tbe",
            oss_stawka,
            None if oss_stawka is None else "tabela stawek państwa",
        ),
    )


def test_znacznik_dostaja_tylko_roz_kor_roz_i_oss(tmp_path):
    katalog = tmp_path / "migracje_do_0432"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] < "0433":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "stara.db")
    db.migruj(conn, katalog=katalog)

    zwykla = _faktura(conn, "FV/2026/1", "FV")
    oss = _faktura(conn, "FV/2026/2", "FV")
    zaliczka = _faktura(conn, "ZAL/2026/1", "ZAL")
    roz = _faktura(conn, "ROZ/2026/1", "ROZ")
    kor_zwyklej = _faktura(conn, "FK/2026/1", "FK", koryguje=zwykla)
    kor_roz = _faktura(conn, "FK/2026/2", "FK", koryguje=roz)
    roz_bez_xml = _faktura(conn, "ROZ/2026/2", "ROZ", sciezka_xml=None)
    _pozycja(conn, zwykla)
    _pozycja(conn, oss, oss_stawka="19")
    conn.commit()

    db.migruj(conn)

    znaczniki = dict(conn.execute("SELECT id, regula_sum FROM faktura_sprzedazy").fetchall())
    assert znaczniki == {
        zwykla: 0,
        oss: 1,
        zaliczka: 0,
        roz: 1,
        kor_zwyklej: 0,
        kor_roz: 1,
        roz_bez_xml: 0,
    }
    conn.close()

"""Strona Kontrahenci, „Do zapłaty”: przelew za kilka faktur jednego dostawcy (art. 108g ustawy o VAT).

Tytuł składa `uslugi.kontrahenci.do_zaplaty` (ta sama lista co CLI i okno). Strona ma go tylko
pokazać pod listą, więc test porównuje tekst z tym, co liczy domena, a nie z własnym składaniem.
Przypadek z zlecenia: trzy faktury zakupu KSeF od jednego dostawcy płacone razem.
"""

from __future__ import annotations

from tests.web.dane_faktur import wstaw_fakture_zakupu

_IDENTYFIKATOR = "1112223344-IZ202703-65ED02180000-E7"


def _trzy_faktury(baza) -> None:
    for i, nr_ksef in enumerate(["KSEF-A", "KSEF-B", "KSEF-C"], start=1):
        wstaw_fakture_zakupu(
            baza,
            faktura_id=i,
            nr_ksef=nr_ksef,
            numer=f"FV/Z/{i}",
            netto="20000.00",
            vat="4600.00",
            brutto="24600.00",
        )
    baza.commit()


def test_trzy_faktury_bez_identyfikatora_pokazuja_numery_i_polecenie(klient, csrf_sesji, baza_ksiegowa):
    _trzy_faktury(baza_ksiegowa)

    html = klient.get("/kontrahenci").text

    assert "Przelew za wszystkie faktury z listy od dostawcy NIP 1112223344" in html
    assert "Za faktury KSeF: KSEF-A; KSEF-B; KSEF-C" in html
    assert "ksef pull" in html


def test_trzy_faktury_z_identyfikatorem_pokazuja_identyfikator(klient, csrf_sesji, baza_ksiegowa):
    _trzy_faktury(baza_ksiegowa)
    baza_ksiegowa.executemany(
        "INSERT INTO ksef_identyfikator_zbiorczy (identyfikator, nr_ksef) VALUES (?, ?)",
        [(_IDENTYFIKATOR, nr) for nr in ["KSEF-A", "KSEF-B", "KSEF-C"]],
    )
    baza_ksiegowa.commit()

    html = klient.get("/kontrahenci").text

    assert f"Identyfikator zbiorczy KSeF {_IDENTYFIKATOR}" in html
    assert "Za faktury KSeF" not in html

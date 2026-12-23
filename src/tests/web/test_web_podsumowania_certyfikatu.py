from __future__ import annotations

from eliczydlo.web.podsumowania_zadan import podsumuj


def test_wynik_wniosku_o_certyfikat_pokazuje_typ_po_polsku():
    wynik = {
        "nazwa": "eliczydlo",
        "typ": "authentication",
        "sciezka_p12": "/tmp/certyfikat.p12",
        "numer_seryjny": "123",
        "numer_referencyjny": "REF-1",
    }
    tekst = " ".join(podsumuj("ksef_wniosek_certyfikat", {"wynik": wynik}))
    assert "Certyfikat wystawiony: eliczydlo" in tekst
    assert "Typ: Authentication (certyfikat do logowania)" in tekst
    assert "Numer seryjny: 123, wniosek: REF-1" in tekst


def test_nieznany_typ_certyfikatu_zostaje_surowy():
    tekst = " ".join(podsumuj("ksef_wniosek_certyfikat", {"wynik": {"typ": "nowy_typ"}}))
    assert "Typ: nowy_typ" in tekst

"""Wydruk kontrolny VAT-UE z pozycją call-off (grupa 4). Kwota CO to znacznik obecności, nie należność,
więc wydruk nie może pokazać jej jako usługi za 1 zł (PRZEM-3#3). Liczby i opisy wpisane ręcznie."""

from __future__ import annotations

from types import SimpleNamespace

from eliczydlo.klienci import polecenia


def _wynik(rodzaj: str, *, stan=(), zmiany=()) -> SimpleNamespace:
    return SimpleNamespace(
        rodzaj=rodzaj,
        okres="2027-01",
        sciezka_xml="vat-ue.xml",
        sha256="ab" * 32,
        stan=stan,
        zmiany=zmiany,
        ostrzezenia=[],
    )


def test_wydruk_vat_ue_pokazuje_call_off_bez_kwoty_w_zl():
    tekst = polecenia.wydruk_kontrolny_vat_ue(
        _wynik(
            "VAT-UE",
            stan=(
                ((("WDT", "DE", "123456789", 1)), 20000),
                ((("CO", "DE", "987654321", 1)), 1),
            ),
        )
    )
    linie = tekst.splitlines()

    assert "  WDT DE 123456789 (flaga 1): 20000 zł" in linie
    assert "  Wysyłka call-off (grupa 4) DE 987654321" in linie
    # Pozycja CO nie jest usługą za 1 zł i nie ma kwoty w wydruku.
    assert not any("USL" in linia for linia in linie)
    assert not any("987654321" in linia and "zł" in linia for linia in linie)


def test_wydruk_korekty_vat_ue_pokazuje_zmiane_call_off_jako_sztuki():
    tekst = polecenia.wydruk_kontrolny_vat_ue(
        _wynik("VAT-UEK", zmiany=(((("CO", "DE", "987654321", 1)), 0, 1),))
    )

    assert "  Wysyłka call-off (grupa 4) DE 987654321: BYŁO 0 szt., JEST 1 szt." in tekst.splitlines()


def test_wydruk_powrotu_call_off_nie_nazywa_sie_wysylka():
    # Flaga 2 w grupie 4 to powrót towaru z magazynu (P_Cd = 2), więc wydruk nie może go opisywać jak wysyłki.
    tekst = polecenia.wydruk_kontrolny_vat_ue(
        _wynik(
            "VAT-UE",
            stan=(
                (("CO", "DE", "987654321", 1), 1),
                (("CO", "DE", "987654321", 2), 1),
            ),
        )
    )
    linie = tekst.splitlines()

    assert "  Wysyłka call-off (grupa 4) DE 987654321" in linie
    assert "  Powrót z call-off (grupa 4) DE 987654321" in linie

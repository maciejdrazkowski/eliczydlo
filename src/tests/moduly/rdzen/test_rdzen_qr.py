"""Kod QR przelewu (`rdzen`): tekst z przykładów N01-3-13 i odmowy dla złych pól."""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.moduly.rdzen.dane_qr import DanePrzelewuQr
from eliczydlo.moduly.rdzen.usluga_qr import kwota_w_kodzie, obraz_qr, tekst_qr
from eliczydlo.silnik.odmowa import Odmowa

RACHUNEK = "61109010140000071219812874"
TEKST_X01 = "|PL|61109010140000071219812874|012345|Urząd Skarbowy|VAT|||"


def test_x01_rachunek_bez_spacji_daje_tekst_z_groszami_i_trzema_pipe() -> None:
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=Decimal("123.45"), odbiorca="Urząd Skarbowy", tytul="VAT")
    assert tekst_qr(p) == TEKST_X01


def test_x02_rachunek_z_pl_i_spacjami_daje_ten_sam_tekst() -> None:
    p = DanePrzelewuQr(
        rachunek="PL 61 1090 1014 0000 0712 1981 2874",
        kwota=Decimal("123.45"),
        odbiorca="Urząd Skarbowy",
        tytul="VAT",
    )
    assert tekst_qr(p) == TEKST_X01


def test_x03_rachunek_z_poczatkiem_62_odmowa_rdzen_qr_rachunek() -> None:
    p = DanePrzelewuQr(
        rachunek="62109010140000071219812874",
        kwota=Decimal("123.45"),
        odbiorca="Urząd Skarbowy",
        tytul="VAT",
    )
    with pytest.raises(Odmowa) as blad:
        tekst_qr(p)
    assert blad.value.kod == "rdzen.qr_rachunek"
    assert blad.value.pole == "rachunek"


def test_x04_nazwa_20_znakow_przechodzi_cala() -> None:
    odbiorca = "Abcdefghi Klmnopqrst"
    assert len(odbiorca) == 20
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=Decimal("123.45"), odbiorca=odbiorca, tytul="VAT")
    assert tekst_qr(p) == "|PL|61109010140000071219812874|012345|Abcdefghi Klmnopqrst|VAT|||"


def test_x04_nazwa_21_znakow_w_dwoch_wyrazach_bez_ostatniego_wyrazu() -> None:
    odbiorca = "Abcdefghij Klmnopqrst"
    assert len(odbiorca) == 21
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=Decimal("123.45"), odbiorca=odbiorca, tytul="VAT")
    assert tekst_qr(p) == "|PL|61109010140000071219812874|012345|Abcdefghij|VAT|||"


def test_x05_jeden_wyraz_25_znakow_daje_pierwsze_20_znakow() -> None:
    odbiorca = "Abcdefghijklmnopqrstuvwxy"
    assert len(odbiorca) == 25
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=Decimal("123.45"), odbiorca=odbiorca, tytul="VAT")
    assert tekst_qr(p) == "|PL|61109010140000071219812874|012345|Abcdefghijklmnopqrst|VAT|||"


def test_x06_tytul_32_znaki_przechodzi() -> None:
    tytul = "abcdefghijklmnopqrstuvwxyzabcdef"
    assert len(tytul) == 32
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=Decimal("123.45"), odbiorca="Urząd Skarbowy", tytul=tytul)
    assert tekst_qr(p) == f"|PL|61109010140000071219812874|012345|Urząd Skarbowy|{tytul}|||"


def test_x06_tytul_33_znaki_odmowa_rdzen_qr_tytul() -> None:
    tytul = "abcdefghijklmnopqrstuvwxyzabcdefg"
    assert len(tytul) == 33
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=Decimal("123.45"), odbiorca="Urząd Skarbowy", tytul=tytul)
    with pytest.raises(Odmowa) as blad:
        tekst_qr(p)
    assert blad.value.kod == "rdzen.qr_tytul"
    assert blad.value.pole == "tytul"


@pytest.mark.parametrize("kwota", [Decimal("0"), Decimal("1.001"), Decimal("-1")])
def test_x07_kwota_0_1_001_i_minus_1_odmowa_rdzen_qr_kwota(kwota: Decimal) -> None:
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=kwota, odbiorca="Urząd Skarbowy", tytul="VAT")
    with pytest.raises(Odmowa) as blad:
        tekst_qr(p)
    assert blad.value.kod == "rdzen.qr_kwota"
    assert blad.value.pole == "kwota"


def test_kwota_10000_odmowa_rdzen_qr_limit_z_komunikatem_o_limicie() -> None:
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=Decimal("10000.00"), odbiorca="Urząd Skarbowy", tytul="VAT")
    with pytest.raises(Odmowa) as blad:
        tekst_qr(p)
    assert blad.value.kod == "rdzen.qr_limit"
    assert blad.value.pole == "kwota"
    assert blad.value.komunikat == "Kwota od 10 000 zł nie mieści się w kodzie QR przelewu."


def test_kwota_9999_99_przechodzi_do_sześciu_cyfr() -> None:
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=Decimal("9999.99"), odbiorca="Urząd Skarbowy", tytul="VAT")
    assert tekst_qr(p) == "|PL|61109010140000071219812874|999999|Urząd Skarbowy|VAT|||"


@pytest.mark.parametrize("kwota", [Decimal("10000"), Decimal("12345.00")])
def test_kwota_od_10000_nie_jest_w_zakresie_kodu(kwota: Decimal) -> None:
    assert kwota_w_kodzie(kwota) is False


def test_kwota_w_kodzie_dla_zera_minus_i_nan_jest_fałszem() -> None:
    assert kwota_w_kodzie(Decimal("0")) is False
    assert kwota_w_kodzie(Decimal("-1")) is False
    assert kwota_w_kodzie(Decimal("NaN")) is False
    assert kwota_w_kodzie(Decimal("9999.99")) is True


def test_x08_nazwa_pusta_odmowa_rdzen_qr_nazwa() -> None:
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=Decimal("123.45"), odbiorca="", tytul="VAT")
    with pytest.raises(Odmowa) as blad:
        tekst_qr(p)
    assert blad.value.kod == "rdzen.qr_nazwa"
    assert blad.value.pole == "odbiorca"


def test_x08_tytul_ze_znakiem_pipe_odmowa_rdzen_qr_znaki() -> None:
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=Decimal("123.45"), odbiorca="Urząd Skarbowy", tytul="VAT|2026")
    with pytest.raises(Odmowa) as blad:
        tekst_qr(p)
    assert blad.value.kod == "rdzen.qr_znaki"
    assert blad.value.pole == "tytul"


def test_obraz_qr_daje_png_z_typem_mime() -> None:
    p = DanePrzelewuQr(rachunek=RACHUNEK, kwota=Decimal("123.45"), odbiorca="Urząd Skarbowy", tytul="VAT")
    plik = obraz_qr(p)
    assert plik.typ_mime == "image/png"
    assert plik.tresc.startswith(b"\x89PNG\r\n\x1a\n")

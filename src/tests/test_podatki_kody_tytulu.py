"""Testy `podatki.kody_tytulu` — słownik (celowo mały) rozwinięć kodu
tytułu ubezpieczenia i normalizacja zapisu."""

from __future__ import annotations

import pytest

from eliczydlo.podatki import kody_tytulu


def test_opis_znanego_kodu():
    assert kody_tytulu.opis("051100") == (
        "Osoba współpracująca z osobą prowadzącą pozarolniczą działalność "
        "oraz osobą fizyczną, o której mowa w art. 18 ust. 1 ustawy z 6.03.2018 r. "
        "Prawo przedsiębiorców (nie tytuł właściciela działalności)"
    )


def test_opis_nieznanego_kodu_zwraca_none_nie_zgaduje():
    assert kody_tytulu.opis("999999") is None


def test_sformatuj_do_czytania_rozbija_na_pary():
    assert kody_tytulu.sformatuj_do_czytania("051100") == "05 11 00"


def test_sformatuj_do_czytania_odmawia_zlego_ksztaltu():
    with pytest.raises(ValueError, match="postacią kanoniczną"):
        kody_tytulu.sformatuj_do_czytania("05 11 00")


def test_znormalizuj_usuwa_spacje():
    assert kody_tytulu.znormalizuj("05 11 00") == "051100"


def test_znormalizuj_usuwa_myslniki():
    assert kody_tytulu.znormalizuj("05-11-00") == "051100"


def test_znormalizuj_juz_kanoniczny_bez_zmian():
    assert kody_tytulu.znormalizuj("051100") == "051100"


def test_znormalizuj_odmawia_gdy_nie_szesc_cyfr():
    with pytest.raises(ValueError, match="nie da się sprowadzić"):
        kody_tytulu.znormalizuj("05 11")

"""Strona zeznania CIT-8 (`/cit/cit8`): odpowiedzi człowieka, odmowy i brak pliku przy odmowie.

Strona woła te same funkcje co CLI (`klienci.polecenia`). Test sprawdza to, co użytkownik
widzi, i to, co zostaje w bazie i na dysku. Spółka z o.o. (JDG nie ma tego ekranu)."""

from __future__ import annotations

import re

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from tests.web.dane_ekranow import liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj
from tests.web.pomocnicze_miesiaca import TOKEN

SPOLKA = pytest.mark.parametrize("forma_prawna", ["sp_zoo"])


TOKEN_DRUGI = "token-cit8-drugi-0123456789"


def _post(klient, csrf: str, sciezka: str, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": TOKEN, **pola})


@SPOLKA
def test_strona_bez_roku_pokazuje_wybor_roku_bez_pytan(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zaloguj(klient, zegar)
    odp = klient.get("/cit/cit8")
    assert odp.status_code == 200
    assert 'name="rok"' in odp.text
    assert "Odpowiedzi na pytania bez źródła" not in odp.text


@SPOLKA
def test_zly_rok_to_400(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zaloguj(klient, zegar)
    assert klient.get("/cit/cit8?rok=dwa").status_code == 400


@SPOLKA
@pokrywa_mutacje("odpowiedz_cit8")
def test_odpowiedz_zapisuje_sie_w_bazie_i_w_dzienniku(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    odp = _post(klient, csrf, "/cit/cit8/odpowiedz", rok="2026", pole="P_20", wartosc="2")
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit8_odpowiedz WHERE rok = 2026 AND pole = 'P_20' AND wartosc = '2'") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_odpowiedz_zapisana'") == 1


@SPOLKA
def test_nieznane_pole_odmowa_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    odp = _post(klient, csrf, "/cit/cit8/odpowiedz", rok="2026", pole="P_999", wartosc="2")
    assert odp.status_code == 409
    assert "Nieznane pole CIT-8" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit8_odpowiedz") == 0


@SPOLKA
@pokrywa_mutacje("zapisz_xml_cit8")
def test_eksport_bez_wzoru_odmawia_i_nie_zostawia_pliku(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    odp = _post(klient, csrf, "/cit/cit8/eksport", rok="2025")
    assert odp.status_code == 409
    assert "2025" in odp.text
    assert not list(ustawienia.cfg.sciezka("eksport").glob("*-cit8.xml"))
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'") == 0


@SPOLKA
@pokrywa_mutacje("zapisz_strate_cit8")
def test_strata_zapisuje_sie_w_bazie_i_w_dzienniku(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    odp = _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_strata WHERE rok_powstania = 2025 AND kwota_grosze = 3000000") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_zapisana'") == 1


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_odliczenie_straty_zapisuje_sie_w_bazie(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    odp = _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM cit_odliczenie_straty WHERE rok = 2026 AND kwota_grosze = 1500000 AND jednorazowe = 0",
    ) == 1


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_jednorazowe_po_rocznym_przechodzi(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="12000000,00", rok="2026")
    _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="1000,00", jednorazowe="")
    odp = _post(
        klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2027", kwota="5000000,00",
        jednorazowe="tak", token_operacji=operacje.nowy_token(),
    )
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM cit_odliczenie_straty WHERE rok = 2027 AND kwota_grosze = 500000000 AND jednorazowe = 1",
    ) == 1


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_drugie_jednorazowe_odmowa_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="12000000,00", rok="2026")
    _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="5000000,00", jednorazowe="tak")
    odp = _post(
        klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2027", kwota="5000000,00",
        jednorazowe="tak", token_operacji=operacje.nowy_token(),
    )
    assert odp.status_code == 409
    assert "raz dla jednej straty" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_odliczenie_ponad_polowe_odmowa_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    odp = _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,01", jednorazowe="")
    assert odp.status_code == 409
    assert "przekracza" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 0


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_powtorka_odliczenia_tym_samym_tokenem_nie_dubluje(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    pierwsze = _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    powtorka = _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    assert pierwsze.status_code == 200
    assert powtorka.status_code == 200
    assert "wcześniejszego wysłania" in powtorka.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_odliczona'") == 1


@SPOLKA
@pokrywa_mutacje("odlicz_strate_cit8")
def test_drugie_odliczenie_za_ten_sam_rok_nowym_tokenem_odmowa(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    odp = _post(
        klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="",
        token_operacji=TOKEN_DRUGI,
    )
    assert odp.status_code == 409
    assert "ma już odliczenie za 2026" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1


@SPOLKA
@pokrywa_mutacje("zapisz_strate_cit8")
def test_powtorka_straty_nie_zapisuje_drugi_raz(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    powtorka = _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    assert powtorka.status_code == 200
    assert "wcześniejszego wysłania" in powtorka.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_zapisana'") == 1


@SPOLKA
@pokrywa_mutacje("odpowiedz_cit8")
def test_kazde_pytanie_ma_wlasny_token(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # Jeden token na całą stronę zamknąłby po pierwszym zapisie resztę pytań jako „powtórkę”.
    csrf = zaloguj(klient, zegar)
    tresc = klient.get("/cit/cit8?rok=2026").text
    tokeny = re.findall(
        r'action="/cit/cit8/odpowiedz">\s*<input type="hidden" name="csrf" value="[^"]*">\s*'
        r'<input type="hidden" name="token_operacji" value="([^"]+)">',
        tresc,
    )
    assert len(tokeny) == len(polecenia.ETYKIETY_ODPOWIEDZI_CIT8)
    assert len(set(tokeny)) == len(tokeny)
    # Skutek: pierwszy zapis tym tokenem zapisuje odpowiedź raz; powtórne wysłanie tego samego formularza
    # pokazuje wynik pierwszego (napis o wcześniejszym wysłaniu) i nie dopisuje wpisu do dziennika.
    # Tabela `cit8_odpowiedz` nie nadaje się do tego dowodu: upsert po (rok, pole) zostawia jeden wiersz
    # także wtedy, gdy zapis wykona się drugi raz.
    dane = {"csrf": csrf, "rok": "2026", "pole": "P_20", "wartosc": "2", "token_operacji": tokeny[0]}
    assert klient.post("/cit/cit8/odpowiedz", data=dane).status_code == 200
    powtorka = klient.post("/cit/cit8/odpowiedz", data=dane)
    assert powtorka.status_code == 200
    assert "wcześniejszego wysłania" in powtorka.text
    assert liczba(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_odpowiedz_zapisana'"
    ) == 1


@SPOLKA
@pokrywa_mutacje("usun_odliczenie_straty_cit8")
def test_usuniecie_odliczenia_przez_strone_wymaga_napisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    """Usunięcie odliczenia CIT: bez pisemnego potwierdzenia odmowa (400), a z napisem usuwa wiersz."""
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    _post(klient, csrf, "/cit/cit8/odlicz", rok_powstania="2025", rok="2026", kwota="15000,00", jednorazowe="")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1

    odp = _post(
        klient, csrf, "/cit/cit8/usun-odliczenie", rok_powstania="2025", rok="2026", potwierdzenie="tak"
    )
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 1

    odp = _post(
        klient, csrf, "/cit/cit8/usun-odliczenie", rok_powstania="2025", rok="2026",
        potwierdzenie="USUŃ ODLICZENIE CIT ZA 2026",
    )
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_odliczenie_straty") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_odliczenie_usuniete'") == 1


@SPOLKA
@pokrywa_mutacje("usun_strate_cit8")
def test_usuniecie_straty_przez_strone_wymaga_napisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    """Usunięcie straty CIT: bez napisu z rokiem powstania odmowa (400), a z nim usuwa wiersz i zapisuje dziennik."""
    csrf = zaloguj(klient, zegar)
    _post(klient, csrf, "/cit/cit8/strata", rok_powstania="2025", kwota="30000,00", rok="2026")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_strata WHERE rok_powstania = 2025") == 1

    odp = _post(klient, csrf, "/cit/cit8/usun", rok_powstania="2025", rok="2026", potwierdzenie="tak")
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_strata WHERE rok_powstania = 2025") == 1

    odp = _post(
        klient, csrf, "/cit/cit8/usun", rok_powstania="2025", rok="2026", potwierdzenie="USUŃ STRATĘ CIT Z 2025",
    )
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM cit_strata") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'cit_strata_usunieta'") == 1

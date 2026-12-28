"""Strona: kurs faktury pierwotnej spoza programu dla korekty w walucie (`POST /faktury-zakup/{id}/kurs-oryginalu`).

Strona woła tę samą funkcję co CLI `kurs oryginal-korekty` (`polecenia.zapisz_kurs_oryginalu_korekty`). Dowód to wiersz
w bazie i wpis w dzienniku, a nie sama odpowiedź HTTP. Wszystkie pola wpisuje człowiek; pusta wartość to odmowa.

Korekta ma prawdziwy plik XML z `NrKSeFFaKorygowanej` faktury, której program nie zna. Bez pliku program nie wiedziałby,
który oryginał koryguje, a test padałby na innej odmowie.
"""

from __future__ import annotations

from pathlib import Path

from tests.web.dane_faktur import TOKEN, liczba, wiersz, wstaw_fakture_zakupu, zapisz_xml_korekty
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN_ORYGINALU = "token-kurs-oryginalu-0123456789ab"


def _korekta_eur(baza, tmp_path: Path) -> None:
    """Korekta KOR -100 EUR netto i -23 EUR VAT z 28.12.2026. Oryginał `KSEF-SPOZA-1` nie jest w programie."""
    wstaw_fakture_zakupu(baza, waluta="EUR", netto="-100.00", vat="-23.00", brutto="-123.00", data_wystawienia="2026-12-28")
    sciezka = zapisz_xml_korekty(tmp_path, "kor-strona", "KSEF-SPOZA-1")
    baza.execute("UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR', sciezka_xml = ? WHERE id = 1", (sciezka,))
    baza.commit()


def _dane(csrf: str, token: str = TOKEN_ORYGINALU, **zmiany: str) -> dict[str, str]:
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "kurs_pit": "4,3000",
        "tabela_pit": "173/A/NBP/2026",
        "kurs_vat": "4,3100",
        "tabela_vat": "173/B/NBP/2026",
        "data_kursu": "2026-12-23",
    }
    dane.update(zmiany)
    return dane


def test_formularz_kursu_oryginalu_pokazuje_sie_tylko_przy_korekcie(klient, csrf_sesji, baza_ksiegowa, tmp_path):
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")
    assert 'action="/faktury-zakup/1/kurs-oryginalu"' not in klient.get("/faktury-zakup/1?rok=2026").text

    _korekta_eur(baza_ksiegowa, tmp_path)
    html = klient.get("/faktury-zakup/1?rok=2026").text
    assert 'action="/faktury-zakup/1/kurs-oryginalu"' in html
    # Tekst mówi o dniach tabel, zgodnie z art. 11a (PIT) i art. 31a (VAT) ustawy.
    assert "tabela z ostatniego dnia roboczego przed wystawieniem faktury pierwotnej" in html
    assert "tabela z ostatniego dnia roboczego przed powstaniem obowiązku podatkowego" in html
    assert "Data tabeli kursu VAT" in html


@pokrywa_mutacje("zapisz_kurs_oryginalu_korekty")
def test_kurs_oryginalu_zapisuje_raz_a_drugi_wpis_zastepuje_pierwszy(klient, csrf_sesji, baza_ksiegowa, ustawienia, tmp_path):
    """Kursy 4,3000 (PIT) i 4,3100 (VAT) z tabel 173/A i 173/B z 23.12.2026. Korekta jeszcze nie jest zaksięgowana,
    więc drugi wpis z kursem PIT 4,2000 zastępuje pierwszy. Wynik pokazuje poprzednią wartość, a dziennik ma obie."""
    _korekta_eur(baza_ksiegowa, tmp_path)
    dane = _dane(csrf_sesji)

    odp = klient.post("/faktury-zakup/1/kurs-oryginalu", data=dane)

    assert odp.status_code == 200, odp.text
    assert wiersz(
        ustawienia,
        "SELECT oryginal_kurs_pit, oryginal_tabela_pit, oryginal_kurs_vat, oryginal_tabela_vat, oryginal_data_kursu "
        "FROM faktura_zakupu WHERE id = 1",
    ) == ("4.3000", "173/A/NBP/2026", "4.3100", "173/B/NBP/2026", "2026-12-23")
    # Ten sam token drugi raz nie dopisuje drugiego zapisu ani wpisu w dzienniku.
    assert klient.post("/faktury-zakup/1/kurs-oryginalu", data=dane).status_code == 200
    assert (
        liczba(
            ustawienia,
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_oryginalu_korekty_zapisany'",
        )
        == 1
    )

    drugi = klient.post(
        "/faktury-zakup/1/kurs-oryginalu",
        data=_dane(csrf_sesji, token=f"{TOKEN_ORYGINALU}-2", kurs_pit="4,2000"),
    )
    assert drugi.status_code == 200, drugi.text
    assert "Zastąpiono" in drugi.text and "PIT 4.3000" in drugi.text
    assert wiersz(ustawienia, "SELECT oryginal_kurs_pit FROM faktura_zakupu WHERE id = 1") == ("4.2000",)
    assert (
        liczba(
            ustawienia,
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_oryginalu_korekty_zapisany'",
        )
        == 2
    )


def test_pusty_kurs_to_odmowa_bez_zapisu(klient, csrf_sesji, baza_ksiegowa, ustawienia, tmp_path):
    """Pusty kurs PIT nie jest zgadywany: 400 z nazwą pola i zero zmian w bazie."""
    _korekta_eur(baza_ksiegowa, tmp_path)

    odp = klient.post(
        "/faktury-zakup/1/kurs-oryginalu",
        data=_dane(csrf_sesji, token=f"{TOKEN_ORYGINALU}-3", kurs_pit=""),
    )

    assert odp.status_code == 400, odp.text
    assert "kurs PIT" in odp.text
    assert wiersz(ustawienia, "SELECT oryginal_kurs_vat FROM faktura_zakupu WHERE id = 1") == (None,)

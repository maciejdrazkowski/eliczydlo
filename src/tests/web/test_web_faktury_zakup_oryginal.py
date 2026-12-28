"""Strona: kurs faktury pierwotnej spoza programu dla korekty w walucie (`POST /faktury-zakup/{id}/kurs-oryginalu`).

Strona woła tę samą funkcję co CLI `kurs oryginal-korekty` (`polecenia.zapisz_kurs_oryginalu_korekty`). Dowód to wiersz
w bazie i wpis w dzienniku, a nie sama odpowiedź HTTP. Wszystkie pola wpisuje człowiek; pusta wartość to odmowa.

Korekta ma prawdziwy plik XML z `NrKSeFFaKorygowanej` faktury, której program nie zna. Bez pliku program nie wiedziałby,
który oryginał koryguje, a test padałby na innej odmowie.

Każdy test wstawia fakturę zakupu id 1 raz. Korektę robi z niej UPDATE (`_zamien_w_korekte_eur`), bez drugiego INSERT
z tym samym id.
"""

from __future__ import annotations

import pytest
from pathlib import Path

from tests.conftest import kontekst_testowy
from tests.test_kpir_korekta_kosztu import _korekta_srodka_eur, _srodek_eur_z_rejestrem
from tests.web import dane_testowe
from tests.web.dane_faktur import TOKEN, liczba, wiersz, wstaw_fakture_zakupu, zapisz_xml_korekty
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN_ORYGINALU = "token-kurs-oryginalu-0123456789ab"


def _zamien_w_korekte_eur(baza, tmp_path: Path) -> None:
    """Zamienia fakturę id 1 w korektę KOR w EUR: -100 EUR netto i -23 EUR VAT, przyjętą i wystawioną 28.12.2026, z XML
    wskazującym fakturę pierwotną `KSEF-SPOZA-1`, której program nie zna. Bez INSERT, tylko UPDATE."""
    sciezka = zapisz_xml_korekty(tmp_path, "kor-strona", "KSEF-SPOZA-1")
    baza.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', netto = '-100.00', vat = '-23.00', brutto = '-123.00', "
        "data_wystawienia = '2026-12-28', data_przyjecia_ksef = '2026-12-28T10:00:00+00:00', "
        "data_nadania_numeru = '2026-12-28', data_trwalego_zapisu = '2026-12-28', rodzaj_faktury = 'KOR', "
        "sciezka_xml = ? WHERE id = 1",
        (sciezka,),
    )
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
    """Zwykła faktura w EUR (VAT, nie korekta) nie ma formularza kursu. Ta sama faktura zamieniona w korektę ma, a tekst
    mówi o dniach tabel: PIT z art. 11a, VAT z art. 31a, z zapisem `Data tabeli kursu VAT`."""
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")
    assert 'action="/faktury-zakup/1/kurs-oryginalu"' not in klient.get("/faktury-zakup/1?rok=2026").text

    _zamien_w_korekte_eur(baza_ksiegowa, tmp_path)
    html = klient.get("/faktury-zakup/1?rok=2026").text
    assert 'action="/faktury-zakup/1/kurs-oryginalu"' in html
    assert "tabela z ostatniego dnia roboczego przed wystawieniem faktury pierwotnej" in html
    assert "tabela z ostatniego dnia roboczego przed powstaniem obowiązku podatkowego" in html
    assert "Data tabeli kursu VAT" in html


@pokrywa_mutacje("zapisz_kurs_oryginalu_korekty")
def test_kurs_oryginalu_zapisuje_raz_a_drugi_wpis_zastepuje_pierwszy(klient, csrf_sesji, baza_ksiegowa, ustawienia, tmp_path):
    """Kursy 4,3000 (PIT) i 4,3100 (VAT) z tabel 173/A i 173/B z 23.12.2026. Korekta jeszcze nie jest zaksięgowana,
    więc drugi wpis z kursem PIT 4,2000 zastępuje pierwszy. Odpowiedź niesie zdanie o zastąpieniu z jednego miejsca,
    a dziennik ma trzy zapisy: pierwszy bez poprzedniego wpisu, drugi z innym tokenem (zastępuje wpis tą samą wartością)
    i trzeci z kursem PIT 4,2000 (zastępuje wpis, a poprzedni idzie do `dane_przed`). Powtórka z tym samym tokenem nie
    zapisuje nic: to ten sam formularz, a nie nowy wpis."""
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")
    _zamien_w_korekte_eur(baza_ksiegowa, tmp_path)
    dane = _dane(csrf_sesji)

    odp = klient.post("/faktury-zakup/1/kurs-oryginalu", data=dane)

    assert odp.status_code == 200, odp.text
    assert wiersz(
        ustawienia,
        "SELECT oryginal_kurs_pit, oryginal_tabela_pit, oryginal_kurs_vat, oryginal_tabela_vat, oryginal_data_kursu "
        "FROM faktura_zakupu WHERE id = 1",
    ) == ("4.3000", "173/A/NBP/2026", "4.3100", "173/B/NBP/2026", "2026-12-23")
    # Formularz zostaje na stronie i pokazuje zapisany wpis, bo korekta nie jest jeszcze zaksięgowana.
    strona = klient.get("/faktury-zakup/1?rok=2026").text
    assert 'action="/faktury-zakup/1/kurs-oryginalu"' in strona
    assert "Zapisany teraz: PIT 4.3000 (173/A/NBP/2026), VAT 4.3100 (173/B/NBP/2026)" in strona
    # Ten sam token drugi raz nie dopisuje drugiego zapisu ani wpisu w dzienniku.
    assert klient.post("/faktury-zakup/1/kurs-oryginalu", data=dane).status_code == 200
    assert (
        liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_oryginalu_korekty_zapisany'")
        == 1
    )
    # Ten sam formularz z innym tokenem zastępuje wpis tą samą wartością. Pierwszy zapis nie ma poprzedniego.
    assert klient.post(
        "/faktury-zakup/1/kurs-oryginalu", data=_dane(csrf_sesji, token=f"{TOKEN_ORYGINALU}-1")
    ).status_code == 200
    assert (
        liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_oryginalu_korekty_zapisany'")
        == 2
    )

    drugi = klient.post(
        "/faktury-zakup/1/kurs-oryginalu",
        data=_dane(csrf_sesji, token=f"{TOKEN_ORYGINALU}-2", kurs_pit="4,2000"),
    )
    assert drugi.status_code == 200, drugi.text
    # Zdanie powstaje w `zdanie_o_zastapieniu` (usługa) i trafia do odpowiedzi strony bez własnego tekstu.
    assert "Zastąpiono poprzedni wpis: PIT 4.3000, VAT 4.3100" in drugi.text
    assert wiersz(ustawienia, "SELECT oryginal_kurs_pit FROM faktura_zakupu WHERE id = 1") == ("4.2000",)
    assert (
        liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_oryginalu_korekty_zapisany'")
        == 3
    )


def test_pusty_kurs_to_odmowa_bez_zapisu(klient, csrf_sesji, baza_ksiegowa, ustawienia, tmp_path):
    """Pusty kurs PIT nie jest zgadywany: 400 z nazwą pola i zero zmian w bazie."""
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")
    _zamien_w_korekte_eur(baza_ksiegowa, tmp_path)

    odp = klient.post(
        "/faktury-zakup/1/kurs-oryginalu",
        data=_dane(csrf_sesji, token=f"{TOKEN_ORYGINALU}-3", kurs_pit=""),
    )

    assert odp.status_code == 400, odp.text
    assert "kurs PIT" in odp.text
    assert wiersz(ustawienia, "SELECT oryginal_kurs_vat FROM faktura_zakupu WHERE id = 1") == (None,)


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_zaksiegowanie_korekty_srodka_bez_czynnego_wiersza_pokazuje_zdanie_o_rozbieznosci(
    klient, csrf_sesji, baza_ksiegowa, ustawienia, tmp_path, forma_prawna
):
    """Strona: korekta środka w EUR bez czynnego wiersza rejestru VAT oryginału, z wcześniejszym wpisem człowieka
    (PIT 4,2000, VAT 4,2500). Wpis zapisuje się przez `POST .../kurs-oryginalu`, zanim oryginał trafi do programu.
    Potem oryginał zostaje zaksięgowany, a jego wiersz rejestru anulowany. Odpowiedź `POST .../zaksieguj` niesie zdanie
    o rozbieżności, bo trasa dokleja `wynik.informacja` w `_opis_zaksiegowania`.
    Ręcznie: korekta -1 000 EUR x 4,3000 = -4 300,00 zł netto (kurs PIT oryginału); kurs VAT oryginału 4,3000."""
    kontekst = kontekst_testowy("strona: korekta srodka")
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    korekta = _korekta_srodka_eur(
        baza_ksiegowa, tmp_path, nr_ksef="WEB-EUR-KOR", netto="-1000.00", vat="-230.00", brutto="-1230.00",
        oryginal="WEB-EUR-SRODEK",
    )
    wpis = klient.post(
        f"/faktury-zakup/{korekta}/kurs-oryginalu",
        data=_dane(csrf_sesji, kurs_pit="4,2000", kurs_vat="4,2500", tabela_vat="173/A/NBP/2026"),
    )
    assert wpis.status_code == 200, wpis.text

    zakup = _srodek_eur_z_rejestrem(baza_ksiegowa, ustawienia.cfg, kontekst, nr_ksef="WEB-EUR-SRODEK")
    baza_ksiegowa.execute(
        "UPDATE rejestr_vat_zakup SET anulowany_powod = 'test: brak czynnego wiersza' WHERE faktura_zakupu_id = ?",
        (zakup,),
    )
    baza_ksiegowa.commit()

    odp = klient.post(
        f"/faktury-zakup/{korekta}/zaksieguj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": f"{TOKEN}-zaksieguj",
            "miesiac": "2026-12",
            "kolumna_kosztu": "15",
            "odliczenie": "pelne",
            "proporcja": "",
            "srodek_trwaly": "nie",
            "przyczyna_korekty": "pozostale",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "Zaksięgowano korektę bez wpisu KPiR i bez wiersza rejestru VAT." in odp.text
    assert "Wpisany ręcznie kurs faktury pierwotnej (PIT 4.2000, VAT 4.2500)" in odp.text
    assert "różni się od kursu z programu (PIT 4.3000, VAT 4.3000)" in odp.text
    assert liczba(
        ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_oryginalu_korekty_rozny_od_wpisu'"
    ) == 1

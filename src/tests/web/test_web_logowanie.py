""" i sesje: hasło + drugi składnik, dławienie, blokada, CSRF, ciasteczka.

Polityka: dławienie hasła od 3. błędu na IPv4 i `/64`, twarda blokada
po 5 złych drugich składnikach przy dobrym haśle na 15 min, bezczynność
30 min, sesja maks. 12 h. Każda próba ląduje w dzienniku logowań `web.db`.

MUTACJA-DOWOD, blokada: w `web/auth/logowanie.py::_rozstrzygnij`
warunek `if bledy >= polityka.BLEDY_DRUGIEGO_DO_BLOKADY:` zamieniono na
`if False:` → czerwone `test_blokada_po_pieciu_zlych_drugich_skladnikach`
i `test_konto_odblokuj_zdejmuje_blokade` (6. próba dostaje 401 zamiast
423); po cofnięciu zielone. (Obecnie tę
gałąź niesie `if magazyn.zablokuj_po_bledach(…)`; mutacje równoległych
prób: `test_web_rownolegle.py`.)

MUTACJA-DOWOD, CSRF: na początku `web/zaleznosci.py::straz_csrf`
dopisano `return` (straż wyłączona) → czerwone
`test_post_bez_tokenu_csrf_to_403` (3 przypadki), `test_zly_token_csrf_to_403`,
`test_post_logowania_bez_tokenu_csrf_to_403` i
`test_csrf_logowania_musi_zgadzac_sie_z_ciasteczkiem`; po cofnięciu zielone.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pyotp
import pytest

from eliczydlo import __main__ as cli
from eliczydlo.konta import magazyn
from eliczydlo.web.auth import polityka
from tests.web.pomocnicze import (
    ADRES,
    HASLO,
    LOGIN,
    csrf_z_strony,
    kod_totp,
    podaj_kod,
    zaloguj,
    zaloguj_haslem,
    zaloz_konto,
)


def _wpisy(web_db):
    return magazyn.dziennik_logowan(web_db)


# --- pełne logowanie i ciasteczka -------------------------------------------


def test_haslo_i_totp_loguja_a_ciasteczko_ma_flagi(klient, konto, zegar, web_db):
    odp = zaloguj_haslem(klient)
    assert odp.status_code == 303 and odp.headers["location"] == "/logowanie/drugi-skladnik"
    odp = podaj_kod(klient, kod_totp(zegar))
    assert odp.status_code == 303 and odp.headers["location"] == "/"
    ciastka = odp.headers.get_list("set-cookie")
    sesja = [c for c in ciastka if c.startswith("__Host-sesja=")]
    assert len(sesja) == 1
    atrybuty = {a.strip().lower() for a in sesja[0].split(";")[1:]}
    assert {"secure", "httponly", "samesite=strict", "path=/"} <= atrybuty
    assert not any(a.startswith("domain") for a in atrybuty)
    assert klient.get("/").status_code == 200
    wyniki = [(w.etap, w.wynik, w.powod) for w in _wpisy(web_db)]
    assert ("haslo", "sukces", "haslo_poprawne") in wyniki
    assert ("drugi_skladnik", "sukces", "totp") in wyniki


def test_ciasteczko_csrf_logowania_ma_flagi(klient):
    odp = klient.get("/logowanie")
    csrf = [c for c in odp.headers.get_list("set-cookie") if c.startswith("__Host-csrf=")]
    assert len(csrf) == 1
    atrybuty = {a.strip().lower() for a in csrf[0].split(";")[1:]}
    assert {"secure", "httponly", "samesite=strict", "path=/"} <= atrybuty


def test_samo_haslo_nie_daje_dostepu(klient, konto):
    """Sesja po haśle (przed drugim składnikiem) nie otwiera stron."""
    assert zaloguj_haslem(klient).status_code == 303
    odp = klient.get("/")
    assert odp.status_code == 303 and odp.headers["location"] == "/logowanie"


def test_konto_bez_drugiego_skladnika_nie_loguje(klient, web_db, zegar):
    from tests.web.pomocnicze import zaloz_konto

    zaloz_konto(web_db, zegar, z_totp=False)
    odp = zaloguj_haslem(klient)
    assert odp.status_code == 403
    assert _wpisy(web_db)[-1].powod == "brak_drugiego_skladnika"


def test_kod_totp_jednorazowy(klient, konto, zegar, web_db):
    kod = kod_totp(zegar)
    zaloguj_haslem(klient)
    assert podaj_kod(klient, kod).status_code == 303
    klient.cookies.clear()
    zaloguj_haslem(klient)
    odp = podaj_kod(klient, kod)
    assert odp.status_code == 401
    assert _wpisy(web_db)[-1].powod == "zly_drugi_skladnik"


def test_kod_zapasowy_dziala_raz(klient, konto, zegar, web_db):
    from eliczydlo.web.auth import kody

    nowe = kody.nowe_kody()
    magazyn.zapisz_kody_zapasowe(web_db, konto.id, kody.skroty(nowe))
    zaloguj_haslem(klient)
    assert podaj_kod(klient, nowe[3].upper()).status_code == 303
    klient.cookies.clear()
    zaloguj_haslem(klient)
    assert podaj_kod(klient, nowe[3]).status_code == 401
    assert len(magazyn.niezuzyte_kody_zapasowe(web_db, konto.id)) == len(nowe) - 1


# --- dławienie hasła (IPv4, /64) ---------------------------------------------


def _zle_haslo(klient, adres):
    return zaloguj_haslem(klient, haslo="zle-haslo-xxxxxxxx", adres=adres)


@pytest.mark.parametrize(
    ("adres_1", "adres_2", "obcy"),
    [
        ("198.51.100.7", "198.51.100.7", "198.51.100.8"),
        ("2001:db8:1:2::10", "2001:db8:1:2:ffff::99", "2001:db8:1:3::10"),
    ],
    ids=["ipv4", "ipv6-64"],
)
def test_dlawienie_od_trzeciego_bledu(klient, konto, zegar, web_db, adres_1, adres_2, obcy):
    """Dwa błędy bez opóźnienia, po trzecim adres (IPv4 albo cała `/64`)
    czeka 5 s, potem 10 s; inny adres (inna `/64`) nie jest dławiony."""
    assert _zle_haslo(klient, adres_1).status_code == 401
    assert _zle_haslo(klient, adres_2).status_code == 401
    assert _zle_haslo(klient, adres_1).status_code == 401  # 3. błąd — od teraz opóźnienie
    odp = _zle_haslo(klient, adres_2)
    assert odp.status_code == 429 and odp.headers["retry-after"] == "5"
    # Dławiony adres nie sprawdza hasła: nawet dobre hasło jest odrzucone.
    assert zaloguj_haslem(klient, adres=adres_1).status_code == 429
    assert _zle_haslo(klient, obcy).status_code == 401
    zegar.przesun(seconds=5)
    assert _zle_haslo(klient, adres_1).status_code == 401  # 4. błąd
    zegar.przesun(seconds=9)
    assert _zle_haslo(klient, adres_2).headers["retry-after"] == "1"
    zegar.przesun(seconds=1)
    assert zaloguj_haslem(klient, adres=adres_2).status_code == 303
    powody = [w.powod for w in _wpisy(web_db) if w.etap == "haslo"]
    # Trzy dławione żądania w jednej minucie to jeden wpis z `powtorzen = 2`
    # (dziennik nie rośnie o wiersz na każde dławione żądanie).
    assert powody.count("dlawienie") == 1
    assert web_db.execute("SELECT sum(powtorzen) FROM dziennik_logowan").fetchone()[0] == 2
    assert powody.count("zle_haslo") == 5


def test_opoznienie_rosnie_i_ma_sufit():
    assert polityka.opoznienie(2) == timedelta(0)
    assert polityka.opoznienie(3) == timedelta(seconds=5)
    assert polityka.opoznienie(4) == timedelta(seconds=10)
    assert polityka.opoznienie(50) == polityka.OPOZNIENIE_MAKS


def test_klucz_adresu():
    assert polityka.klucz_adresu("203.0.113.5") == "203.0.113.5"
    assert polityka.klucz_adresu("2001:db8:1:2:3:4:5:6") == "2001:db8:1:2::/64"
    assert polityka.klucz_adresu("::ffff:203.0.113.5") == "203.0.113.5"
    with pytest.raises(ValueError):
        polityka.klucz_adresu("nie-adres")


def test_udane_logowanie_zeruje_dlawienie(klient, konto, zegar):
    """Trzy błędy o t0 dają opóźnienie 5 s, które udane logowanie o t0+5 s kasuje. Po kolejnych 30 s
    błędne hasła pod rząd dostają 401, a 4. błąd dopiero po 5 s czekania. Bez zerowania pierwsze z nich
    byłoby 4. błędem (opóźnienie 5 s już minęło), a drugie 5. błędem z opóźnieniem 10 s od pierwszego, czyli 429."""
    for _ in range(3):
        _zle_haslo(klient, ADRES)
    zegar.przesun(seconds=5)
    zaloguj(klient, zegar)
    klient.cookies.clear()
    zegar.przesun(seconds=30)
    assert _zle_haslo(klient, ADRES).status_code == 401  # 1. błąd po sukcesie: licznik od zera
    assert _zle_haslo(klient, ADRES).status_code == 401  # 2. błąd, bez opóźnienia
    assert _zle_haslo(klient, ADRES).status_code == 401  # 3. błąd: przed czwartym czeka 5 s


# --- X-Real-IP: jedyne źródło adresu -------------------------------------------


def test_x_forwarded_for_nie_zmienia_adresu(klient, konto, web_db):
    for numer in range(3):
        strona = klient.get("/logowanie")
        klient.post(
            "/logowanie",
            data={"login": LOGIN, "haslo": "zle-haslo-xxxxxxxx", "csrf": csrf_z_strony(strona.text)},
            headers={"X-Forwarded-For": f"10.0.0.{numer}"},
        )
    strona = klient.get("/logowanie")
    odp = klient.post(
        "/logowanie",
        data={"login": LOGIN, "haslo": HASLO, "csrf": csrf_z_strony(strona.text)},
        headers={"X-Forwarded-For": "10.9.9.9"},
    )
    assert odp.status_code == 429
    assert {w.adres for w in _wpisy(web_db) if w.etap == "haslo"} == {ADRES}


def test_bez_x_real_ip_logowanie_odmowa_i_wpis(aplikacja, konto, web_db):
    from fastapi.testclient import TestClient

    with TestClient(aplikacja, base_url="https://testserver", follow_redirects=False) as k:
        strona = k.get("/logowanie")
        odp = k.post(
            "/logowanie",
            data={"login": LOGIN, "haslo": HASLO, "csrf": csrf_z_strony(strona.text)},
            headers={"X-Forwarded-For": "198.51.100.1"},
        )
    assert odp.status_code == 400
    wpis = _wpisy(web_db)[-1]
    assert (wpis.wynik, wpis.powod, wpis.adres) == ("odmowa", "brak_adresu_klienta", "")


# --- twarda blokada po złych drugich składnikach -------------------------------


def _piec_zlych(klient, web_db):
    zaloguj_haslem(klient)
    for numer in range(polityka.BLEDY_DRUGIEGO_DO_BLOKADY - 1):
        odp = podaj_kod(klient, "000000")
        assert odp.status_code == 401, (numer, odp.text)
    return podaj_kod(klient, "000000")


def test_blokada_po_pieciu_zlych_drugich_skladnikach(klient, konto, zegar, web_db):
    odp = _piec_zlych(klient, web_db)
    assert odp.status_code == 423
    konto_po = magazyn.konto_po_loginie(web_db, LOGIN)
    assert konto_po is not None and konto_po.zablokowane_do == zegar() + polityka.CZAS_BLOKADY
    # Zablokowane konto: dobre hasło i dobry kod nie wpuszczają.
    klient.cookies.clear()
    assert zaloguj_haslem(klient).status_code == 423
    # Złe hasło przy blokadzie nie zdradza blokady.
    assert zaloguj_haslem(klient, haslo="zle-haslo-xxxxxxxx").status_code == 401
    zegar.przesun(minutes=15)
    zaloguj(klient, zegar)
    wpisy = [(w.etap, w.wynik, w.powod) for w in _wpisy(web_db)]
    assert wpisy.count(("drugi_skladnik", "odmowa", "zly_drugi_skladnik")) == 4
    assert ("drugi_skladnik", "blokada", "zablokowano_po_bledach") in wpisy
    assert ("haslo", "blokada", "konto_zablokowane") in wpisy


def test_konto_odblokuj_zdejmuje_blokade(klient, konto, zegar, web_db, podmiot_web, capsys):
    assert _piec_zlych(klient, web_db).status_code == 423
    klient.cookies.clear()
    assert zaloguj_haslem(klient).status_code == 423
    kod = cli.main(["--config", str(podmiot_web), "web", "konto-odblokuj", "--login", LOGIN])
    assert kod == 0, capsys.readouterr().out
    assert "Odblokowano" in capsys.readouterr().out
    zegar.przesun(seconds=30)
    zaloguj(klient, zegar)
    assert _wpisy(web_db)[-1].powod == "totp"
    assert any(w.etap == "serwis" and w.powod == "konto-odblokuj" for w in _wpisy(web_db))


def test_kazda_proba_zostawia_wpis(klient, konto, zegar, web_db):
    przed = len(_wpisy(web_db))
    _zle_haslo(klient, ADRES)  # 1
    zaloguj_haslem(klient)  # 2
    podaj_kod(klient, "000000")  # 3
    podaj_kod(klient, kod_totp(zegar))  # 4
    assert len(_wpisy(web_db)) == przed + 4


# --- sesja: bezczynność, czas bezwzględny, wylogowanie -------------------------


def test_bezczynnosc_30_min_konczy_sesje(klient, konto, zegar):
    zaloguj(klient, zegar)
    zegar.przesun(minutes=29)
    assert klient.get("/").status_code == 200  # aktywność odnawia licznik
    zegar.przesun(minutes=29)
    assert klient.get("/").status_code == 200
    zegar.przesun(minutes=30)
    odp = klient.get("/")
    assert odp.status_code == 303 and odp.headers["location"] == "/logowanie"


def test_odpytywanie_zadania_nie_odnawia_bezczynnosci(klient, konto, zegar):
    """Karta z niedokończonym zadaniem odpytuje `/zadania/…` co 2 s; to nie
    jest aktywność właściciela i nie przedłuża sesji.
    MUTACJA-DOWOD: `odnotuj_aktywnosc` także dla odpytania → sesja żyje, czerwone."""
    zaloguj(klient, zegar)
    for _ in range(2):
        zegar.przesun(minutes=10)
        assert klient.get("/zadania/" + "a" * 43).status_code != 303
    zegar.przesun(minutes=15)  # 35 min od logowania, 15 min od ostatniego odpytania
    odp = klient.get("/")
    assert odp.status_code == 303 and odp.headers["location"] == "/logowanie"


def test_sesja_maks_12_godzin_mimo_aktywnosci(klient, konto, zegar, web_db):
    zaloguj(klient, zegar)
    for _ in range(int(polityka.SESJA_MAKS / timedelta(minutes=20)) - 1):
        zegar.przesun(minutes=20)
        assert klient.get("/").status_code == 200
    zegar.przesun(minutes=20)
    assert klient.get("/").status_code == 303
    assert web_db.execute("SELECT count(*) FROM sesja").fetchone()[0] == 0


def test_wylogowanie_uniewaznia_sesje_po_stronie_serwera(klient, konto, zegar, web_db):
    csrf = zaloguj(klient, zegar)
    ciastko = klient.cookies.get("__Host-sesja")
    # Kontrola: zachowane ciasteczko z żywą sesją niesie żądanie i daje 200, zanim sesja zostanie zamknięta.
    assert klient.get("/", headers={"Cookie": f"__Host-sesja={ciastko}"}).status_code == 200
    odp = klient.post("/wyloguj", data={"csrf": csrf})
    assert odp.status_code == 303 and odp.headers["location"] == "/logowanie"
    assert web_db.execute("SELECT count(*) FROM sesja").fetchone()[0] == 0
    # Zachowane ciasteczko po wylogowaniu nie działa. Idzie nagłówkiem `Cookie`: ciasteczko ustawione z
    # `domain="testserver"` cookiejar nie wysyła pod hostem testserver, więc 303 nie dowodziłby odrzucenia.
    assert klient.get("/", headers={"Cookie": f"__Host-sesja={ciastko}"}).status_code == 303
    assert _wpisy(web_db)[-1].etap == "wylogowanie"


def test_token_sprzed_drugiego_skladnika_nie_przezywa_logowania(klient, konto, zegar):
    zaloguj_haslem(klient)
    przed = klient.cookies.get("__Host-sesja")
    podaj_kod(klient, kod_totp(zegar))
    zywy = klient.cookies.get("__Host-sesja")
    assert zywy != przed
    # Token niesie nagłówek `Cookie` (patrz test wylogowania). Kontrola: żywy token daje 200,
    # więc dopiero 303 dla starego tokenu dowodzi, że serwer go odrzuca.
    klient.cookies.clear()
    assert klient.get("/", headers={"Cookie": f"__Host-sesja={zywy}"}).status_code == 200
    assert klient.get("/", headers={"Cookie": f"__Host-sesja={przed}"}).status_code == 303


def test_sesja_po_hasle_wygasa_po_5_min(klient, konto, zegar):
    zaloguj_haslem(klient)
    zegar.przesun(minutes=5)
    odp = klient.get("/logowanie/drugi-skladnik")
    assert odp.status_code == 303 and odp.headers["location"] == "/logowanie"
    odp = klient.post(
        "/logowanie/drugi-skladnik",
        data={"kod": kod_totp(zegar), "csrf": klient.cookies.get("__Host-csrf")},
    )
    assert odp.status_code == 401
    assert klient.get("/").status_code == 303


# --- CSRF ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "adres", ["/wyloguj", "/pulpit/integralnosc", "/zadania/biala-lista"]
)
def test_post_bez_tokenu_csrf_to_403(klient, konto, zegar, web_db, adres):
    zaloguj(klient, zegar)
    odp = klient.post(adres, data={"token_operacji": "t" * 24})
    assert odp.status_code == 403
    assert web_db.execute("SELECT count(*) FROM sesja").fetchone()[0] == 1


def test_post_logowania_bez_tokenu_csrf_to_403(klient, konto, web_db):
    klient.get("/logowanie")
    przed = len(_wpisy(web_db))
    odp = klient.post("/logowanie", data={"login": LOGIN, "haslo": HASLO})
    assert odp.status_code == 403
    assert len(_wpisy(web_db)) == przed  # odrzucone przed jakąkolwiek próbą hasła


def test_zly_token_csrf_to_403(klient, konto, zegar):
    zaloguj(klient, zegar)
    assert klient.post("/wyloguj", data={"csrf": "x" * 43}).status_code == 403
    assert klient.post("/wyloguj", headers={"X-CSRF-Token": "x" * 43}).status_code == 403
    # Token logowania (podpisany ciasteczkiem) nie zastępuje tokenu sesji.
    assert klient.post("/wyloguj", data={"csrf": klient.cookies.get("__Host-csrf")}).status_code == 403


def test_csrf_logowania_musi_zgadzac_sie_z_ciasteczkiem(klient, konto):
    strona = klient.get("/logowanie")
    csrf = csrf_z_strony(strona.text)
    klient.cookies.clear()
    odp = klient.post("/logowanie", data={"login": LOGIN, "haslo": HASLO, "csrf": csrf})
    assert odp.status_code == 403


# --- próba drugiego składnika przerwana śmiercią procesu ---------
# Logika: `test_web_dostepnosc.py`; tu tylko odpowiedzi strony.


def _zawies_proby(web_db, konto_id, zegar):
    """Pobiera cały limit prób i nic z nimi nie robi (proces padł przed `potwierdz`)."""
    for _ in range(polityka.BLEDY_DRUGIEGO_DO_BLOKADY):
        assert magazyn.pobierz_probe_drugiego(
            web_db,
            konto_id,
            teraz=zegar(),
            limit=polityka.BLEDY_DRUGIEGO_DO_BLOKADY,
            czas_blokady=polityka.CZAS_BLOKADY,
            zawieszona_po=polityka.CZAS_ZAWIESZENIA_PROBY,
        )


def test_429_wstrzymane_podaje_wyjscie_konto_odblokuj(klient, konto, zegar, web_db):
    assert zaloguj_haslem(klient).status_code == 303
    _zawies_proby(web_db, konto.id, zegar)
    odp = podaj_kod(klient, kod_totp(zegar))
    assert odp.status_code == 429
    assert "eliczydlo web konto-odblokuj" in odp.text


def test_zawieszona_proba_przez_http_to_blokada_423_i_potem_logowanie(klient, konto, zegar, web_db):
    assert zaloguj_haslem(klient).status_code == 303
    _zawies_proby(web_db, konto.id, zegar)
    zegar.przesun(seconds=61)
    odp = podaj_kod(klient, kod_totp(zegar))
    assert odp.status_code == 423 and "Konto zablokowane do" in odp.text
    klient.cookies.clear()
    zegar.przesun(minutes=15)
    assert zaloguj_haslem(klient).status_code == 303
    assert podaj_kod(klient, kod_totp(zegar)).status_code == 303


def test_awaria_zapisu_sesji_po_rejestracji_totp_cofa_skladnik_i_kody(klient, web_db, zegar, monkeypatch):
    """Pierwszy TOTP rejestrowany poprawnym kodem, potem awaria zapisu sesji po rejestracji.
    Oczekiwane: konto nie ma składnika ani kodów zapasowych, bo cała rejestracja wycofana."""
    konto = zaloz_konto(web_db, zegar, z_totp=False)
    strona = klient.get(f"/logowanie/link/{konto.link}")
    odp = klient.post(
        f"/logowanie/link/{konto.link}",
        data={"login": LOGIN, "haslo": HASLO, "csrf": csrf_z_strony(strona.text)},
    )
    assert odp.status_code == 303 and odp.headers["location"] == "/logowanie/rejestracja"
    strona = klient.get("/logowanie/rejestracja")
    trafienie = re.search(r"Klucz do wpisania ręcznie: <code>([A-Z2-7]+)</code>", strona.text)
    assert trafienie is not None
    oryginalna = magazyn.zmien_dane_sesji

    def zapis_po_rejestracji(conn, skrot_tokenu, dane):
        if "totp" not in dane:
            raise RuntimeError("awaria zapisu sesji")
        oryginalna(conn, skrot_tokenu, dane)

    monkeypatch.setattr(magazyn, "zmien_dane_sesji", zapis_po_rejestracji)
    with pytest.raises(RuntimeError, match="awaria zapisu sesji"):
        klient.post(
            "/logowanie/rejestracja/totp",
            data={"kod": pyotp.TOTP(trafienie.group(1)).at(zegar()), "csrf": csrf_z_strony(strona.text)},
        )
    assert magazyn.drugie_skladniki(web_db, konto.id) == []
    assert magazyn.niezuzyte_kody_zapasowe(web_db, konto.id) == []

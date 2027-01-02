"""Spójność katalogu `deploy/` z kodem programu i sama ze sobą.

`systemd-analyze verify` (deploy/sprawdz_unity.sh) sprawdza składnię jednostek, ale nie to, czy:
- piaskownica wrappera `/usr/local/bin/eliczydlo`, timerów i workera jest tą samą piaskownicą co
  `eliczydlo-cli@.service` (rozjazd = polecenie właściciela z innymi prawami niż timer);
- `RuntimeDirectory=eliczydlo-sock` jest wyłącznie w unicie web (R2-N1: inaczej koniec biegu timera kasuje
  gniazdo strony);
- nazwy timerów to te, które program czyta;
- config serwera ma klucze z p. 11, a pola firmy są przepisane z configu laptopa, nie zgadnięte (reguła 5),
  z wyjątkiem 6 pól uzupełnianych na serwerze: te mają we wzorze zostać puste i być oznaczone;
- lista domen proxy obejmuje każdy host, z którym łączy się kod;
- instaluj.sh zakłada jednostki podmiotu pod NIP-em z configu i drop-in DNS proxy tylko przy resolverze
  127.0.0.53;
- każde polecenie z instrukcji docs/INSTALACJA-SERWERA.md wykonuje test instalacji .github/workflows/serwer.yml.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import sekrety
from eliczydlo.edeklaracje import bramka
from eliczydlo.klienci import sesja
from eliczydlo.kontrahenci import bialalista, gus, vies
from eliczydlo.proxy.serwer import wczytaj_liste_domen
from eliczydlo.uslugi import harmonogram
from eliczydlo.worker import petla

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy"
SYSTEMD = DEPLOY / "systemd"
NIP_JDG = "1122003017"
PYTHON_VENV = "/usr/local/lib/eliczydlo/venv/bin/python"

#: Klucze, którymi jednostki CLI wolno się różnić od wzorca `eliczydlo-cli@.service`: polecenie, czas i
#: priorytet zadania. Poświadczenia i ExecStartPre pilnuje `test_poswiadczenia_i_execstartpre_jak_w_cli`.
_KLUCZE_POLECENIA = {"Type", "ExecStart", "ExecStartPre", "TimeoutStartSec", "LoadCredentialEncrypted"}
_KLUCZE_PRIORYTETU = {"CPUWeight", "IOWeight", "Nice"}


def _sekcje(sciezka: Path) -> dict[str, list[tuple[str, str]]]:
    sekcje: dict[str, list[tuple[str, str]]] = {}
    biezaca = ""
    for surowa in sciezka.read_bytes().decode("utf-8").splitlines():
        linia = surowa.strip()
        if not linia or linia.startswith("#"):
            continue
        if linia.startswith("[") and linia.endswith("]"):
            biezaca = linia[1:-1]
            sekcje.setdefault(biezaca, [])
            continue
        klucz, _, wartosc = linia.partition("=")
        sekcje[biezaca].append((klucz.strip(), wartosc.strip()))
    return sekcje


def _service(nazwa: str) -> list[tuple[str, str]]:
    return _sekcje(SYSTEMD / nazwa)["Service"]


def _wrapper() -> list[tuple[str, str]]:
    tekst = (DEPLOY / "bin" / "eliczydlo").read_bytes().decode("utf-8")
    blok = re.search(r"^WLASCIWOSCI=\(\n(.*?)^\)", tekst, re.S | re.M)
    assert blok, "deploy/bin/eliczydlo: brak tablicy WLASCIWOSCI=( ... )"
    slowa = shlex.split(blok.group(1), comments=True)
    assert slowa[::2] == ["-p"] * (len(slowa) // 2), slowa
    return [tuple(w.split("=", 1)) for w in slowa[1::2]]  # type: ignore[misc]


def _bez(pary: list[tuple[str, str]], klucze: set[str]) -> Counter[tuple[str, str]]:
    return Counter(p for p in pary if p[0] not in klucze)


JEDNOSTKI_CLI = [
    "eliczydlo-worker.service",
    f"eliczydlo-ksef-pull-{NIP_JDG}.service",
    f"eliczydlo-backup-{NIP_JDG}.service",
]
#: Usługi bez kodu programu i bez configu: proxy (sam pakiet `eliczydlo.proxy`), przestrzeń sieciowa, mostek.
JEDNOSTKI_BEZ_PROGRAMU = {"eliczydlo-proxy.service", "eliczydlo-siec.service", "eliczydlo-proxy-most.service"}


@pytest.mark.parametrize("nazwa", JEDNOSTKI_CLI)
def test_piaskownica_jak_cli(nazwa):
    wzorzec = _bez(_service("eliczydlo-cli@.service"), _KLUCZE_POLECENIA | _KLUCZE_PRIORYTETU | {"Restart", "RestartSec"})
    jednostka = _bez(_service(nazwa), _KLUCZE_POLECENIA | _KLUCZE_PRIORYTETU | {"Restart", "RestartSec"})
    assert jednostka == wzorzec, (nazwa, jednostka - wzorzec, wzorzec - jednostka)


@pytest.mark.parametrize("nazwa", ["eliczydlo-cli@.service", *JEDNOSTKI_CLI])
def test_poswiadczenia_i_execstartpre_jak_w_cli(nazwa):
    """`_KLUCZE_POLECENIA` pomija LoadCredentialEncrypted i ExecStartPre, więc ten test je pilnuje. Bez
    `proxy_haslo` jednostka nie złoży HTTPS_PROXY i nie dojdzie do KSeF; bez kopii rclone.conf backup i
    pobieranie z KSeF nie znajdą remote'u. Oczekiwane wartości przepisane z `eliczydlo-cli@.service`."""
    poswiadczenia = [p for p in _service(nazwa) if p[0] in {"LoadCredentialEncrypted", "ExecStartPre"}]
    assert poswiadczenia == [
        ("LoadCredentialEncrypted", "proxy_haslo:/etc/eliczydlo/creds/proxy_haslo.cred"),
        ("ExecStartPre", "-/usr/bin/install -m 0600 /etc/eliczydlo/rclone.conf /tmp/rclone.conf"),
    ], nazwa


def test_wrapper_ma_piaskownice_cli():
    wzorzec = _bez(_service("eliczydlo-cli@.service"), _KLUCZE_POLECENIA)
    wrapper = _bez(_wrapper(), set())
    assert wrapper == wzorzec, (wrapper - wzorzec, wzorzec - wrapper)


def test_runtime_directory_tylko_w_web():
    for plik in sorted(SYSTEMD.iterdir()):
        klucze = {k for k, _ in _sekcje(plik).get("Service", [])}
        if plik.name == "eliczydlo-web.service":
            assert ("RuntimeDirectory", "eliczydlo-sock") in _service(plik.name)
        else:
            assert not klucze & {"RuntimeDirectory", "RuntimeDirectoryMode"}, plik.name
    assert "RuntimeDirectory" not in (DEPLOY / "bin" / "eliczydlo").read_bytes().decode("utf-8")


def test_web_bez_sieci_i_bez_poswiadczen_ksef():
    web = dict(_service("eliczydlo-web.service"))
    assert web["PrivateNetwork"] == "yes"
    assert web["IPAddressDeny"] == "any"
    assert web["RestrictAddressFamilies"] == "AF_UNIX"
    poswiadczenia = [v.split(":", 1)[0] for k, v in _service("eliczydlo-web.service") if k == "LoadCredentialEncrypted"]
    assert poswiadczenia == ["totp_klucz", "sesja_klucz"]


def test_kazdy_unit_programu_ma_jawny_config_i_rejestr():
    oczekiwane = (
        "Environment",
        "ELICZYDLO_CONFIG=/var/lib/eliczydlo/config.toml ELICZYDLO_REJESTR=/var/lib/eliczydlo/rejestr.toml",
    )
    for plik in sorted(SYSTEMD.glob("*.service")):
        if plik.name in JEDNOSTKI_BEZ_PROGRAMU:
            assert not any("ELICZYDLO_CONFIG" in v for _, v in _service(plik.name))  # nie czytają configu
            continue
        assert oczekiwane in _service(plik.name), plik.name
        for klucz, wartosc in _service(plik.name):
            if klucz == "ExecStart":
                assert wartosc.startswith(PYTHON_VENV + " -m "), (plik.name, wartosc)


def test_proxy_i_worker_wskazuja_istniejace_moduly():
    import importlib.util

    assert "-m eliczydlo.proxy " in dict(_service("eliczydlo-proxy.service"))["ExecStart"]
    assert dict(_service("eliczydlo-worker.service"))["ExecStart"].endswith("-m eliczydlo.worker")
    for modul in ("eliczydlo.proxy.__main__", "eliczydlo.worker.__main__"):
        assert importlib.util.find_spec(modul) is not None, modul


# --- sieć: prywatna przestrzeń, mostek, proxy na gnieździe unix --------------------

NETNS = "/run/netns/eliczydlo"
MOSTEK = "eliczydlo-proxy-most.socket"


def _wartosci(nazwa: str, sekcja: str, klucz: str) -> list[str]:
    return [v for k, v in _sekcje(SYSTEMD / nazwa).get(sekcja, []) if k == klucz]


def _wlasciwosci_z_bloku(plik: Path, poczatek: str) -> list[tuple[str, str]]:
    """Pary `-p Klucz=Wartość` z polecenia `systemd-run` zaczynającego się od `poczatek` (do linii bez `\\`)."""
    tekst = plik.read_bytes().decode("utf-8")
    start = tekst.index(poczatek)
    koniec = start
    while True:
        koniec = tekst.index("\n", koniec + 1)
        if not tekst[:koniec].endswith("\\"):
            break
    slowa = shlex.split(tekst[start:koniec].replace("\\\n", " "))
    return [tuple(slowa[i + 1].split("=", 1)) for i, s in enumerate(slowa) if s == "-p"]  # type: ignore[misc]


def _zaleznosci_wrappera() -> list[tuple[str, str]]:
    tekst = (DEPLOY / "bin" / "eliczydlo").read_bytes().decode("utf-8")
    blok = re.search(r"^ZALEZNOSCI=\(\n(.*?)^\)", tekst, re.S | re.M)
    assert blok, "deploy/bin/eliczydlo: brak tablicy ZALEZNOSCI=( ... )"
    slowa = shlex.split(blok.group(1))
    return [tuple(w.split("=", 1)) for w in slowa[1::2]]  # type: ignore[misc]


@pytest.mark.parametrize("nazwa", ["eliczydlo-cli@.service", *JEDNOSTKI_CLI])
def test_procesy_eliczydlo_w_prywatnej_przestrzeni_z_mostkiem(nazwa):
    """IPAddressAllow=localhost bez własnej przestrzeni = dostęp do KAŻDEGO portu loopbacku hosta
    (proxy 3128 bez hasła, grafana, redis): defekt wykryty na serwerze."""
    assert dict(_service(nazwa))["NetworkNamespacePath"] == NETNS
    assert _wartosci(nazwa, "Unit", "Requires") == [MOSTEK]
    assert MOSTEK in " ".join(_wartosci(nazwa, "Unit", "After")).split()


def test_wrapper_ma_zaleznosci_cli():
    wzorzec = [(k, v) for k, v in _sekcje(SYSTEMD / "eliczydlo-cli@.service")["Unit"] if k in {"Requires", "After"}]
    assert _zaleznosci_wrappera() == wzorzec


def test_localhost_tylko_we_wlasnej_przestrzeni_sieciowej():
    """Każdy, kto ma IPAddressAllow=localhost, ma też własną przestrzeń sieciową (unity, wrapper, bramka)."""
    for plik in sorted(SYSTEMD.glob("*.service")):
        uslugi = dict(_service(plik.name))
        if uslugi.get("IPAddressAllow") == "localhost":
            assert uslugi.get("NetworkNamespacePath") == NETNS or uslugi.get("PrivateNetwork") == "yes", plik.name
    wrapper = dict(_wrapper())
    assert wrapper["IPAddressAllow"] == "localhost" and wrapper["NetworkNamespacePath"] == NETNS
    bramka = dict(_wlasciwosci_z_bloku(DEPLOY / "bramka_serwer.sh", "\nsystemd-run "))
    assert bramka["IPAddressAllow"] == "localhost" and bramka["PrivateNetwork"] == "yes"


def test_mostek_w_przestrzeni_na_adresie_z_sesji_do_gniazda_proxy():
    gniazdo_mostka = dict(_sekcje(SYSTEMD / MOSTEK)["Socket"])
    assert gniazdo_mostka["ListenStream"] == sesja.PROXY_HOST_PORT  # ten adres składa HTTPS_PROXY
    assert gniazdo_mostka["NetworkNamespacePath"] == NETNS
    assert _wartosci(MOSTEK, "Unit", "Requires") == ["eliczydlo-siec.service"]
    assert "ip netns add eliczydlo" in " ".join(_wartosci("eliczydlo-siec.service", "Service", "ExecStart"))
    assert f"[ -e {NETNS} ]" in " ".join(_wartosci("eliczydlo-siec.service", "Service", "ExecStart"))

    gniazdo_proxy = dict(_sekcje(SYSTEMD / "eliczydlo-proxy.socket")["Socket"])
    most = dict(_service("eliczydlo-proxy-most.service"))
    assert most["ExecStart"] == f"/usr/lib/systemd/systemd-socket-proxyd {gniazdo_proxy['ListenStream']}"
    assert most["PrivateNetwork"] == "yes"
    assert most["RestrictAddressFamilies"] == "AF_UNIX"
    assert most["DynamicUser"] == "yes"
    assert most["SupplementaryGroups"] == gniazdo_proxy["SocketGroup"]


def test_proxy_tylko_na_gniezdzie_unix_dla_grupy_mostka():
    gniazdo_proxy = dict(_sekcje(SYSTEMD / "eliczydlo-proxy.socket")["Socket"])
    assert gniazdo_proxy["ListenStream"] == "/run/eliczydlo-proxy/proxy.sock"
    assert (gniazdo_proxy["SocketUser"], gniazdo_proxy["SocketMode"]) == ("root", "0660")
    grupa = gniazdo_proxy["SocketGroup"]
    instaluj = (DEPLOY / "instaluj.sh").read_bytes().decode("utf-8")
    assert f"groupadd --system {grupa}\n" in instaluj
    assert not re.search(rf"(useradd|usermod|gpasswd)[^\n]*{grupa}", instaluj)  # bez stałych członków
    proxy = dict(_service("eliczydlo-proxy.service"))
    assert proxy["ExecStart"].endswith("-m eliczydlo.proxy --domeny /etc/eliczydlo/proxy-domeny.txt")
    assert "127.0.0.0/8" in " ".join(v for k, v in _service("eliczydlo-proxy.service") if k == "IPAddressDeny")
    # Port TCP ma wyłącznie mostek, i to w przestrzeni eliczydlo, nie na hoście.
    for plik in sorted(SYSTEMD.glob("*.socket")):
        for adres in _wartosci(plik.name, "Socket", "ListenStream"):
            assert adres.startswith("/") or plik.name == MOSTEK, (plik.name, adres)


def test_sprawdz_siec_ma_siec_workera():
    """Test kontraktowy biegnie w tej samej sieci co worker, inaczej niczego nie dowodzi."""
    klucze = {"User", "Group", "NetworkNamespacePath", "IPAddressDeny", "IPAddressAllow", "RestrictAddressFamilies"}
    test = _wlasciwosci_z_bloku(DEPLOY / "sprawdz_siec.sh", "\nif systemd-run ")
    worker = _service("eliczydlo-worker.service")
    assert sorted(p for p in test if p[0] in klucze) == sorted(p for p in worker if p[0] in klucze)
    zaleznosci = [(k, v) for k, v in _sekcje(SYSTEMD / "eliczydlo-worker.service")["Unit"] if k in {"Requires", "After"}]
    assert [p for p in test if p[0] in {"Requires", "After"}] == zaleznosci
    kontrakt = (DEPLOY / "sprawdz_siec.py").read_bytes().decode("utf-8")
    for port in ("3128", "3000", "6379"):
        assert f'("127.0.0.1", {port},' in kontrakt
    host, port = sesja.PROXY_HOST_PORT.split(":")
    assert f'PROXY = ("{host}", {port})' in kontrakt


# --- config serwera ------------------------------------------------------------------------------


@pytest.fixture
def cfg_serwera() -> core_config.Konfiguracja:
    return core_config.wczytaj(sciezka_config=DEPLOY / "config-serwer.toml")


def test_config_serwera_ma_klucze_z_15_p11(cfg_serwera):
    assert sesja.migracja_przy_starcie(cfg_serwera) is False
    assert sekrety.zrodlo_sekretow(cfg_serwera) == sekrety.ZRODLO_SYSTEMD
    assert harmonogram.system_harmonogramu(cfg_serwera) == "systemd"
    assert petla.ustawienia(cfg_serwera) == petla.UstawieniaWorkera(limit_porzucenia_s=3600, odstep_s=2.0)
    assert "xsd" not in cfg_serwera.dane_surowe["sciezki"]  # schemy z koła, nie ze ścieżki laptopa
    assert "katalog" not in cfg_serwera.dane_surowe["sekrety"]
    assert cfg_serwera.firma_nip == NIP_JDG


def test_timery_maja_nazwy_ktore_czyta_program(cfg_serwera):
    for nazwa, polecenie in (
        (harmonogram.nazwa_zadania(cfg_serwera), "faktury pobierz-zakupy"),
        (harmonogram.nazwa_zadania_backupu(cfg_serwera), "rdzen kopia-wyslij"),
    ):
        assert (SYSTEMD / f"{nazwa}.timer").is_file(), nazwa
        assert (SYSTEMD / f"{nazwa}.service").is_file(), nazwa
        assert dict(_sekcje(SYSTEMD / f"{nazwa}.timer")["Timer"])["Unit"] == f"{nazwa}.service"
        assert any(polecenie in v for k, v in _service(f"{nazwa}.service") if k == "ExecStart")


#: Pola wzoru celowo puste: uzupełnia się je na serwerze, w configu powstałym z tego wzoru
#: (`README.md`). Wzór jest plikiem wdrożeniowym w repo i nie nosi tych danych z configu
#: laptopa, więc jako jedyne z tych sekcji nie są porównywane z `config.toml`. Każde z nich musi we wzorze
#: istnieć, mieć pustą wartość i znacznik `ZNACZNIK_UZUPELNIENIA` obok (`test_pola_uzupelniane_na_serwerze_…`).
POLA_UZUPELNIANE_NA_SERWERZE = frozenset(
    {
        ("firma", "adres"),
        ("faktura", "logo"),
        ("faktura", "znak_wodny"),
        ("podatnik", "imie"),
        ("podatnik", "nazwisko"),
        ("podatnik", "data_urodzenia"),
        ("podatnik", "email"),
        ("podatnik", "adres_zamieszkania"),
        ("dzialalnosc", "data_rozpoczecia"),
        ("dzialalnosc", "status_vat"),
        ("jpk", "kwota_przychodu_2024"),
        ("jpk", "kwota_przychodu_2025"),
        ("jpk", "kod_urzedu_skarbowego"),
        ("zus", "nazwa_skrocona_platnika"),
        ("zus", "rachunek_skladkowy"),
    }
)
#: Znacznik w komentarzu bezpośrednio nad polem albo nad grupą następujących po sobie pól, do której ono należy.
ZNACZNIK_UZUPELNIENIA = "DO UZUPEŁNIENIA"
_LINIA_POLA = re.compile(r"^([A-Za-z0-9_-]+)\s*=")


def _pola_ze_znacznikiem(tekst: str) -> set[tuple[str, str]]:
    """`(sekcja, klucz)` pól wzoru z `ZNACZNIK_UZUPELNIENIA` w komentarzu bezpośrednio nad sobą.

    Komentarz nad pierwszym polem obejmuje całą grupę pól następujących bezpośrednio po sobie (komentarz nad
    `data_urodzenia` znacznikuje też `email`). Pusta linia, nagłówek sekcji i linia niebędąca polem kończą
    grupę; komentarz bez znacznika nad polem odbiera mu znacznik poprzedniej grupy.
    """
    znaczniki: set[tuple[str, str]] = set()
    sekcja = ""
    komentarze: list[str] = []  # blok komentarzy bezpośrednio nad bieżącą linią
    grupa_ze_znacznikiem = False
    for surowa in tekst.splitlines():
        linia = surowa.strip()
        if linia.startswith("#"):
            komentarze.append(linia)
            continue
        pole = _LINIA_POLA.match(linia) if linia else None
        if pole:
            if komentarze:  # własny blok komentarza otwiera nową grupę pól
                grupa_ze_znacznikiem = any(ZNACZNIK_UZUPELNIENIA in k for k in komentarze)
            if grupa_ze_znacznikiem:
                znaczniki.add((sekcja, pole.group(1)))
        else:
            grupa_ze_znacznikiem = False
            if linia.startswith("["):
                sekcja = linia.strip("[]")
        komentarze = []
    return znaczniki


@pytest.mark.parametrize(
    "sekcja", ["firma", "faktura", "podatnik", "dzialalnosc", "ksef", "podatki", "jpk", "zus"]
)
def test_pola_firmy_przepisane_z_configu_laptopa(cfg_serwera, sekcja):
    laptop = core_config.wczytaj(sciezka_config=REPO / "config.toml")
    serwer = dict(cfg_serwera.dane_surowe[sekcja])
    wzor = dict(laptop.dane_surowe[sekcja])
    # Pól uzupełnianych na serwerze nie porównujemy z laptopem (ich kontrakt pilnuje
    # test_pola_uzupelniane_na_serwerze_sa_puste_ze_znacznikiem). Każde inne pole sekcji, także
    # nowo dodane do któregokolwiek pliku, nadal musi być w obu takie samo.
    uzupelniane = {k for s, k in POLA_UZUPELNIANE_NA_SERWERZE if s == sekcja}
    serwer_bez = {k: v for k, v in serwer.items() if k not in uzupelniane}
    wzor_bez = {k: v for k, v in wzor.items() if k not in uzupelniane}
    assert serwer_bez == wzor_bez


def test_wzor_serwera_nie_nosi_cudzych_danych_urzedu_i_firmy(cfg_serwera):
    # Imię, nazwisko, data rozpoczęcia, status VAT i nazwa skrócona płatnika we wzorze są puste: program odmawia,
    # zamiast wysłać do urzędu dane z przykładowego configu (AGENTS.md, reguła 5).
    with pytest.raises(core_config.KonfiguracjaError, match="imie"):
        cfg_serwera.podatnik_imie
    with pytest.raises(core_config.KonfiguracjaError, match="nazwisko"):
        cfg_serwera.podatnik_nazwisko
    with pytest.raises(core_config.KonfiguracjaError, match="data_rozpoczecia"):
        cfg_serwera.data_rozpoczecia
    with pytest.raises(core_config.KonfiguracjaError, match="status_vat"):
        cfg_serwera.status_vat
    with pytest.raises(core_config.KonfiguracjaError, match="nazwa_skrocona_platnika"):
        cfg_serwera.zus_nazwa_skrocona_platnika


@pytest.mark.parametrize("sekcja, klucz", sorted(POLA_UZUPELNIANE_NA_SERWERZE))
def test_pola_uzupelniane_na_serwerze_sa_puste_ze_znacznikiem(cfg_serwera, sekcja, klucz):
    wzor = (DEPLOY / "config-serwer.toml").read_bytes().decode("utf-8")
    pole = f"deploy/config-serwer.toml: {sekcja}.{klucz}"
    assert klucz in cfg_serwera.dane_surowe.get(sekcja, {}), f"{pole}: brak klucza we wzorze"
    # Porównanie przez zmienną: przy nieudanym teście pytest nie wypisze wartości z pliku.
    puste = cfg_serwera.dane_surowe[sekcja][klucz] == ""
    assert puste, f"{pole}: pole uzupelniane na serwerze ma we wzorze zostać puste"
    assert (sekcja, klucz) in _pola_ze_znacznikiem(wzor), (
        f'{pole}: nad polem (albo nad jego grupą pól) brak komentarza "{ZNACZNIK_UZUPELNIENIA}"'
    )


def test_serwer_startuje_w_ksef_test(cfg_serwera):
    """Produkcja KSeF przyjmuje faktury nieodwołalnie: świeży serwer startuje w środowisku testowym,
    przejście na prod jest osobnym krokiem instrukcji."""
    assert cfg_serwera.ksef_srodowisko_domyslne == "test"


def test_cele_backupu_jak_na_laptopie(cfg_serwera):
    laptop = core_config.wczytaj(sciezka_config=REPO / "config.toml")
    assert cfg_serwera.dane_surowe["backup"]["cele"] == laptop.dane_surowe["backup"]["cele"]
    assert cfg_serwera.dane_surowe["backup"]["rclone_remote_crypt"] == laptop.dane_surowe["backup"]["rclone_remote_crypt"]


# --- proxy ---------------------------------------------------------------------------------------


def _hosty_z_configu(dane: dict) -> set[str]:
    hosty = {urlsplit(s["base_url"]).hostname for s in dane["ksef"]["srodowiska"].values()}
    hosty |= {urlsplit(u).hostname for u in dane["jpk"]["bramka"].values()}
    return {h for h in hosty if h}


def test_lista_domen_obejmuje_hosty_z_kodu_i_configow(cfg_serwera):
    domeny = wczytaj_liste_domen((DEPLOY / "proxy-domeny.txt").read_bytes().decode("utf-8"))
    laptop = core_config.wczytaj(sciezka_config=REPO / "config.toml")
    hosty = _hosty_z_configu(laptop.dane_surowe) | _hosty_z_configu(cfg_serwera.dane_surowe)
    hosty |= {urlsplit(bialalista._BASE_URL).hostname, urlsplit(bialalista._BASE_URL_RACHUNEK).hostname}
    hosty |= {urlsplit(adres).hostname for adres in gus._ADRESY.values()}
    hosty |= {urlsplit(vies._BASE_URL).hostname}
    hosty |= {urlsplit(adres).hostname for adres in bramka.ADRESY.values() if adres}
    assert hosty <= set(domeny.dokladne), hosty - set(domeny.dokladne)


def test_host_poczty_z_wzorca_serwera_jest_na_liscie_proxy(cfg_serwera):
    """Wysyłka e-mailem idzie z workera i CLI przez proxy: proces ma sam loopback, a `smtplib` nie czyta
    HTTPS_PROXY, więc `uslugi.mail._tunel` robi CONNECT. Host:port z `[mail]` wzorca musi być na liście,
    inaczej proxy odmówi i każda wysyłka się nie uda. Ręcznie: port 587 z `[mail]` jest w zbiorze portów hosta."""
    domeny = wczytaj_liste_domen((DEPLOY / "proxy-domeny.txt").read_bytes().decode("utf-8"))
    poczta = cfg_serwera.dane_surowe["mail"]
    porty = domeny.dokladne.get(poczta["host"], frozenset())
    assert int(poczta["port"]) in porty, (poczta["host"], poczta["port"])


# --- pliki wykonywane na serwerze ------------------------------------------------------------------

SKRYPTY = sorted([*DEPLOY.glob("*.sh"), DEPLOY / "bin" / "eliczydlo"])


@pytest.mark.parametrize("skrypt", SKRYPTY, ids=lambda p: p.name)
def test_skrypty_lf_bash_i_set_euo(skrypt):
    """CRLF w skrypcie bash = `$'\\r': command not found` dopiero na serwerze (`* -text`, git nie konwertuje)."""
    tresc = skrypt.read_bytes()
    assert b"\r" not in tresc
    assert tresc.startswith(b"#!/bin/bash\n")
    assert b"\nset -euo pipefail\n" in tresc


def test_jednostki_i_caddy_bez_crlf():
    for plik in [*SYSTEMD.iterdir(), DEPLOY / "caddy" / "eliczydlo.caddy", DEPLOY / "tmpfiles.d" / "eliczydlo.conf", DEPLOY / "sprawdz_siec.py"]:
        assert b"\r" not in plik.read_bytes(), plik.name


def test_caddy_przekazuje_do_gniazda_web_z_csp():
    """Każdy `handle` (ogólny i trasy wgrywania) przekazuje do
    gniazda web z X-Real-IP od Caddy; żaden nie odpowiada już 503."""
    tekst = (DEPLOY / "caddy" / "eliczydlo.caddy").read_bytes().decode("utf-8")
    aktywne = [l.strip() for l in tekst.splitlines() if l.strip() and not l.strip().startswith("#")]
    assert aktywne[0] == "eliczydlo.kowalski.example {"
    assert not any(l.startswith("respond") for l in aktywne)
    assert aktywne.count("handle {") + sum(l.startswith("handle /") for l in aktywne) == aktywne.count(
        "reverse_proxy unix//run/eliczydlo-sock/web.sock {"
    )
    # Blok `nowe.` (nowa strona) ma własny `reverse_proxy` do strona.sock i nie ma `handle`.
    assert aktywne.count("header_up X-Real-IP {remote_host}") == sum(
        l.startswith("reverse_proxy unix//run/eliczydlo-sock/") for l in aktywne
    )
    # `?`: Caddy dokłada CSP tylko, gdy aplikacja nie wysłała własnej
    assert "?Content-Security-Policy \"default-src 'self'\"" in aktywne


def _limity_caddy(tekst: str) -> dict[str, int]:
    """Limit `max_size` każdego `handle` z pliku Caddy; klucz `""` to ogólny `handle {`."""
    limity: dict[str, int] = {}
    sciezka: str | None = None
    for linia in tekst.splitlines():
        l = linia.strip()
        if not l or l.startswith("#"):
            continue
        if not linia[0].isspace() and l.endswith(" {"):
            # Każdy blok strony zaczyna się od nowa, więc `max_size` spoza `handle` nie nadpisuje limitu ogólnego.
            sciezka = None
        elif l == "handle {":
            sciezka = ""
        elif l.startswith("handle /"):
            sciezka = l.removeprefix("handle ").removesuffix(" {")
        elif l.startswith("max_size ") and sciezka is not None:
            limity[sciezka] = int(l.split()[1].removesuffix("MiB")) * 1024 * 1024
    return limity


def _limit_caddy_dla(sciezka: str, limity: dict[str, int]) -> int:
    """Caddy dopasowuje `handle` w kolejności: dokładna ścieżka, potem wzorzec `/x/*`, potem ogólny."""
    if sciezka in limity:
        return limity[sciezka]
    for wzorzec, limit in limity.items():
        if wzorzec.endswith("/*") and sciezka.startswith(wzorzec[:-1]):
            return limit
    return limity[""]


def test_caddy_przepuszcza_co_aplikacja_przyjmuje_na_kazdej_trasie_wgrywania():
    """Caddy odrzuca żądanie przed aplikacją, więc jego limit trasy nie może być mniejszy od
    limitu aplikacji: pliku z `Ekran.limity_wgrywania` plus narzut multipart.

    Ręcznie: podgląd JPK to 8 MiB + 64 KiB = 8 256 KiB i musi mieścić się w 9 MiB (9 216 KiB);
    wyciąg albo umowa to 1 MiB + 64 KiB = 1 088 KiB, pod 2 MiB. Przed poprawką `/vat-jpk/podglad-plik`,
    `/bank/csv` i `/dokumenty/umowa` szły pod ogólnym 1 MiB i Caddy odrzucał pliki, które aplikacja przyjmuje.
    """
    from eliczydlo.web import ekrany, limity

    limity_caddy = _limity_caddy((DEPLOY / "caddy" / "eliczydlo.caddy").read_text(encoding="utf-8"))
    limity_aplikacji = ekrany.limity_wgrywania(ekrany.zaladuj())
    assert limity_aplikacji

    for sciezka, limit in limity_aplikacji.items():
        wymagany = limit + limity.NARZUT_MULTIPART
        assert _limit_caddy_dla(sciezka, limity_caddy) >= wymagany, sciezka
    assert limity_aplikacji["/vat-jpk/podglad-plik"] + limity.NARZUT_MULTIPART == 8256 * 1024
    assert _limit_caddy_dla("/vat-jpk/podglad-plik", limity_caddy) == 9 * 1024 * 1024


# --- instaluj.sh: jednostki podmiotu i DNS proxy ----------------------------------------------------

NIP_INNY = "1122003046"
tylko_linux = pytest.mark.skipif(sys.platform == "win32", reason="deploy/instaluj.sh działa tylko na serwerze Linux")


def _instaluj_sh(tmp_path: Path, polecenia: str) -> subprocess.CompletedProcess[str]:
    """`polecenia` po `source deploy/instaluj.sh` (bez `main`), z katalogami serwera przestawionymi na `tmp_path`.

    Python venv to interpreter testów (`nip_z_configu` potrzebuje tylko tomllib). Zamiast systemd i instalacji
    plików z prawami roota: zapis wywołań `systemd-analyze` i zwykłe kopiowanie do katalogu jednostek.
    """
    venv_bin = tmp_path / "lib" / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "python").symlink_to(sys.executable)
    (tmp_path / "unity").mkdir()
    skrypt = f"""
source {shlex.quote(str(DEPLOY / "instaluj.sh"))}
T={shlex.quote(str(tmp_path))}
LIB=$T/lib UNITY=$T/unity CONFIG=$T/config.toml RESOLV=$T/resolv.conf
systemctl() {{ :; }}
systemd-analyze() {{ printf '%s\\n' "$@" >"$T/verify.txt"; }}
poswiadczenia() {{ :; }}
zainstaluj_plik() {{ case "$2" in "$UNITY"/*) install -m "$3" "$1" "$2" ;; *) return 1 ;; esac; }}
{polecenia}
"""
    return subprocess.run(["bash", "-euo", "pipefail", "-c", skrypt], capture_output=True, text=True, check=False)


def _config_z_nipem(tmp_path: Path, nip: str) -> None:
    wzor = (DEPLOY / "config-serwer.toml").read_bytes().decode("utf-8")
    assert f'\nnip = "{NIP_JDG}"\n' in wzor
    (tmp_path / "config.toml").write_text(wzor.replace(f'\nnip = "{NIP_JDG}"\n', f'\nnip = "{nip}"\n'), encoding="utf-8")


@tylko_linux
def test_nieudany_zapis_pliku_przerywa_instalacje(tmp_path):
    """Brak: wywołania `zainstaluj_plik` mają `|| true` albo stoją w `if`, co wyłącza errexit
    w funkcji, a bezwarunkowe `return 0` zgłaszało sukces po nieudanym `install`. Stara
    jednostka albo lista domen zostawała po cichu.

    Test woła prawdziwą funkcję (`_instaluj_sh` podmienia ją atrapą), z prawami właściciela
    bieżącego użytkownika, a źródło nie istnieje, więc `install` musi się nie udać.

    MUTACJA-DOWOD: usunięcie `|| blad` przy `install` czerwieni ten test (skrypt dochodzi do ZAKONCZONO)."""
    skrypt = (
        f"source {shlex.quote(str(DEPLOY / 'instaluj.sh'))}\n"
        f"zainstaluj_plik {shlex.quote(str(tmp_path / 'brak.conf'))} "
        f"{shlex.quote(str(tmp_path / 'cel.conf'))} 0644 \"$(id -un):$(id -gn)\" || true\n"
        "echo ZAKONCZONO\n"
    )
    wynik = subprocess.run(["bash", "-c", skrypt], capture_output=True, text=True, check=False)
    assert wynik.returncode == 1, wynik.stderr
    assert "nie zapisałem" in wynik.stderr
    assert "ZAKONCZONO" not in wynik.stdout


@tylko_linux
def test_zatrzymanie_przed_podmiana_obejmuje_uslugi_podmiotow_i_zdalne_slice(tmp_path):
    """Brak: przed podmianą venv zatrzymywano web, worker, proxy i timery. Usługi podmiotów
    (ksef-pull, backup) i jednostki wrappera w `eliczydlo-zdalne.slice` biegały dalej na starym kodzie
    i po przestawieniu dowiązania doczytywały moduły nowej wersji.

    Atrapa `systemctl` filtruje `list-units` jak prawdziwy systemd: pyta o aktywne jednostki bez
    filtra timerów, a stara lista (same timery) nie widzi żadnej usługi.

    MUTACJA-DOWOD: powrót do zapytania o `eliczydlo-*.timer` czerwieni ten test."""
    # `systemctl stop UNIT...`: atrapa zapisuje same jednostki, bez czasownika `stop` z pierwszego argumentu.
    stop = tmp_path / "stop.txt"
    skrypt = (
        f"source {shlex.quote(str(DEPLOY / 'instaluj.sh'))}\n"
        "systemctl() {\n"
        "\tcase \"$*\" in\n"
        "\t\t*--state=active*) printf '%s\\n' eliczydlo-web.service eliczydlo-ksef-pull-1122003017.service "
        "eliczydlo-backup-1122003017.service eliczydlo-zdalne.slice ;;\n"
        "\t\tlist-units*) ;;\n"
        f"\t\tstop*) shift; printf '%s\\n' \"$@\" >{shlex.quote(str(stop))} ;;\n"
        "\tesac\n"
        "}\n"
        "zatrzymaj_aktywne\n"
    )
    wynik = subprocess.run(["bash", "-c", skrypt], capture_output=True, text=True, check=False)
    assert wynik.returncode == 0, wynik.stderr
    zatrzymane = set(stop.read_text(encoding="utf-8").split())
    assert zatrzymane == {
        "eliczydlo-web.service",
        "eliczydlo-ksef-pull-1122003017.service",
        "eliczydlo-backup-1122003017.service",
        "eliczydlo-zdalne.slice",
    }


@tylko_linux
def test_instaluj_zaklada_jednostki_podmiotu_pod_nipem_z_configu(tmp_path):
    _config_z_nipem(tmp_path, NIP_INNY)
    (tmp_path / "resolv.conf").write_text("nameserver 192.0.2.1\n", encoding="utf-8")
    wynik = _instaluj_sh(tmp_path, f"unity {shlex.quote(str(REPO))}")
    assert wynik.returncode == 0, wynik.stderr
    wzorce = sorted(p.name for p in SYSTEMD.glob(f"*-{NIP_JDG}.*"))
    assert wzorce, "brak wzorców jednostek podmiotu w deploy/systemd"
    for nazwa in wzorce:
        plik = tmp_path / "unity" / nazwa.replace(NIP_JDG, NIP_INNY)
        assert plik.is_file(), plik.name
        tresc = plik.read_text(encoding="utf-8")
        assert NIP_JDG not in tresc, plik.name
        assert tresc == (SYSTEMD / nazwa).read_text(encoding="utf-8").replace(NIP_JDG, NIP_INNY)
    assert not list((tmp_path / "unity").glob(f"*{NIP_JDG}*"))
    sprawdzane = (tmp_path / "verify.txt").read_text(encoding="utf-8").split()
    assert f"eliczydlo-cli@{NIP_INNY}.service" in sprawdzane
    assert f"eliczydlo-backup-{NIP_INNY}.timer" in sprawdzane
    assert not [n for n in sprawdzane if NIP_JDG in n]
    assert f"jednostki podmiotu {NIP_INNY}" in wynik.stdout


@tylko_linux
def test_instaluj_bez_configu_pomija_jednostki_podmiotu(tmp_path):
    (tmp_path / "resolv.conf").write_text("nameserver 192.0.2.1\n", encoding="utf-8")
    wynik = _instaluj_sh(tmp_path, f"unity {shlex.quote(str(REPO))}")
    assert wynik.returncode == 0, wynik.stderr
    wspolne = {p.name for p in SYSTEMD.iterdir() if f"-{NIP_JDG}." not in p.name}
    assert {p.name for p in (tmp_path / "unity").iterdir()} == wspolne
    assert "eliczydlo-cli@1122003017.service" in (tmp_path / "verify.txt").read_text(encoding="utf-8").split()


@tylko_linux
def test_instaluj_odmawia_nipu_z_kreskami(tmp_path):
    _config_z_nipem(tmp_path, "112-200-30-46")
    (tmp_path / "resolv.conf").write_text("nameserver 192.0.2.1\n", encoding="utf-8")
    wynik = _instaluj_sh(tmp_path, f"unity {shlex.quote(str(REPO))}")
    assert wynik.returncode != 0
    assert "oczekiwane 10 cyfr" in wynik.stderr
    assert not list((tmp_path / "unity").iterdir())


@tylko_linux
def test_zwykly_bieg_zostawia_zmieniona_jednostke_podmiotu(tmp_path):
    """Zainstalowana jednostka podmiotu, która różni się od wzorca, zostaje: timer już na niej działa, a nowa treść
    wchodzi dopiero etapem `podmien-jednostki` przy przełączeniu firmy. Brakująca jednostka powstaje z wzorca.

    MUTACJA-DOWOD: usunięcie warunku `cmp -s` w `unity` nadpisuje starą treść i czerwieni pierwszą asercję."""
    _config_z_nipem(tmp_path, NIP_INNY)
    (tmp_path / "resolv.conf").write_text("nameserver 192.0.2.1\n", encoding="utf-8")
    stara = "[Unit]\nDescription=stara jednostka\n"
    wynik = _instaluj_sh(
        tmp_path,
        f"printf '%s' {shlex.quote(stara)} >\"$UNITY/eliczydlo-backup-{NIP_INNY}.service\"\n"
        f"unity {shlex.quote(str(REPO))}",
    )
    assert wynik.returncode == 0, wynik.stderr
    assert (tmp_path / "unity" / f"eliczydlo-backup-{NIP_INNY}.service").read_text(encoding="utf-8") == stara
    assert f"jednostka eliczydlo-backup-{NIP_INNY}.service różni się od wzorca i zostaje" in wynik.stdout
    assert f"podmien-jednostki {NIP_INNY}" in wynik.stdout
    wzor = (SYSTEMD / f"eliczydlo-ksef-pull-{NIP_JDG}.service").read_text(encoding="utf-8").replace(NIP_JDG, NIP_INNY)
    assert (tmp_path / "unity" / f"eliczydlo-ksef-pull-{NIP_INNY}.service").read_text(encoding="utf-8") == wzor


@tylko_linux
def test_podmien_jednostki_wchodzi_tylko_z_nipem_firmy(tmp_path):
    """Etap przy przełączeniu firmy: cudzy NIP odmawia i nic nie rusza; NIP firmy podmienia wszystkie jednostki
    podmiotu z nowego wzorca. Atrapy `systemctl` i `systemd-analyze` nie włączają ani nie uruchamiają niczego.

    MUTACJA-DOWOD: pominięcie porównania z `[firma] nip` przepuszcza cudzy NIP i czerwieni pierwszą część testu."""
    stara = "stara\n"
    odmowa = tmp_path / "odmowa"
    odmowa.mkdir()
    _config_z_nipem(odmowa, NIP_INNY)
    (odmowa / "resolv.conf").write_text("nameserver 192.0.2.1\n", encoding="utf-8")
    wynik = _instaluj_sh(
        odmowa,
        f"printf '%s' {shlex.quote(stara)} >\"$UNITY/eliczydlo-backup-{NIP_INNY}.service\"\n"
        f"podmien_jednostki {NIP_JDG} {shlex.quote(str(DEPLOY))}",
    )
    assert wynik.returncode != 0
    assert "nie jest NIP-em podmiotu" in wynik.stderr
    assert (odmowa / "unity" / f"eliczydlo-backup-{NIP_INNY}.service").read_text(encoding="utf-8") == stara

    zgoda = tmp_path / "zgoda"
    zgoda.mkdir()
    _config_z_nipem(zgoda, NIP_INNY)
    (zgoda / "resolv.conf").write_text("nameserver 192.0.2.1\n", encoding="utf-8")
    wynik = _instaluj_sh(
        zgoda,
        f"printf '%s' {shlex.quote(stara)} >\"$UNITY/eliczydlo-backup-{NIP_INNY}.service\"\n"
        f"podmien_jednostki {NIP_INNY} {shlex.quote(str(DEPLOY))}",
    )
    assert wynik.returncode == 0, wynik.stderr
    wzorce = sorted(SYSTEMD.glob(f"*-{NIP_JDG}.*"))
    assert {p.name for p in (zgoda / "unity").iterdir()} == {p.name.replace(NIP_JDG, NIP_INNY) for p in wzorce}
    for wzorzec in wzorce:
        nazwa = wzorzec.name.replace(NIP_JDG, NIP_INNY)
        tresc = (zgoda / "unity" / nazwa).read_text(encoding="utf-8")
        assert tresc == wzorzec.read_text(encoding="utf-8").replace(NIP_JDG, NIP_INNY), nazwa
    assert set((zgoda / "verify.txt").read_text(encoding="utf-8").split()) == {
        p.name.replace(NIP_JDG, NIP_INNY) for p in wzorce
    }
    assert "bez enable i bez startu" in wynik.stdout


def test_etap_podmiany_jest_w_skrypcie_i_w_instrukcji():
    skrypt = (DEPLOY / "instaluj.sh").read_text(encoding="utf-8")
    assert 'if [ -f "$UNITY/$nazwa" ] && ! cmp -s "$tmp" "$UNITY/$nazwa"; then' in skrypt
    assert "podmien-jednostki)" in skrypt
    assert "podmien-jednostki <NIP>" in skrypt
    instrukcja = (REPO / "docs" / "INSTALACJA-SERWERA.md").read_text(encoding="utf-8")
    assert "etap `podmien-jednostki`" in instrukcja


@tylko_linux
@pytest.mark.parametrize(
    "resolv, drop_in",
    [
        ("nameserver 127.0.0.53\noptions edns0 trust-ad\n", True),
        ("# systemd-resolved\nnameserver 127.0.0.53\n", True),
        ("nameserver 192.0.2.1\nnameserver 2001:db8::1\n", False),
        ("nameserver 127.0.0.530\n", False),
        ("# nameserver 127.0.0.53\nnameserver 192.0.2.1\n", False),
    ],
)
def test_drop_in_dns_proxy_tylko_przy_resolverze_systemd(tmp_path, resolv, drop_in):
    (tmp_path / "resolv.conf").write_text(resolv, encoding="utf-8")
    katalog = tmp_path / "unity" / "eliczydlo-proxy.service.d"
    # Stary drop-in z poprzedniej instalacji znika, gdy resolver przestał być lokalny.
    wynik = _instaluj_sh(tmp_path, 'install -d "$UNITY/eliczydlo-proxy.service.d"; echo stary >"$UNITY/eliczydlo-proxy.service.d/10-dns-lokalny.conf"; dns_proxy')
    assert wynik.returncode == 0, wynik.stderr
    plik = katalog / "10-dns-lokalny.conf"
    assert plik.is_file() is drop_in
    if drop_in:
        sekcje = _sekcje(plik)
        assert sekcje == {"Service": [("IPAddressAllow", "127.0.0.53/32")]}
    # Proxy bez drop-inu nie ma żadnego wyjątku od IPAddressDeny dla loopbacku.
    assert not [w for k, w in _service("eliczydlo-proxy.service") if k == "IPAddressAllow"]
    assert ("IPAddressDeny", "127.0.0.0/8 ::1/128") in _service("eliczydlo-proxy.service")


@tylko_linux
def test_lista_domen_wchodzi_dopiero_po_przelaczeniu_kodu(tmp_path):
    """Wpis `wzorzec:` wchodzi na dysk po `kod` (przełączenie venv), nie w `katalogi`: stary kod z nową listą
    nie wstaje, więc lista nie może wyprzedzić kodu. Kolejność wywołań `main` to kolejność instalacji."""
    (tmp_path / "resolv.conf").write_text("nameserver 192.0.2.1\n", encoding="utf-8")
    wynik = _instaluj_sh(
        tmp_path,
        f"""
wymagaj_roota() {{ :; }}
dziennik() {{ echo "$1" >>"$T/kolejnosc"; }}
uzytkownicy() {{ dziennik uzytkownicy; }}
katalogi() {{ dziennik katalogi; }}
sekrety_wlasne() {{ dziennik sekrety; }}
kod() {{ dziennik kod; }}
lista_domen_proxy() {{ dziennik lista; }}
unity() {{ dziennik unity; }}
main {shlex.quote(str(REPO))}
""",
    )
    assert wynik.returncode == 0, wynik.stderr
    kolejnosc = (tmp_path / "kolejnosc").read_text(encoding="utf-8").split()
    assert kolejnosc == ["uzytkownicy", "katalogi", "sekrety", "kod", "lista", "unity"]
    # Prawdziwe `katalogi` nie kopiują listy (wykonać go tu nie można: kopiuje do /etc i tworzy katalogi systemowe).
    tekst = (DEPLOY / "instaluj.sh").read_bytes().decode("utf-8")
    katalogi_tekst = tekst.split("\nkatalogi() {\n", 1)[1].split("\n}\n", 1)[0]
    assert "proxy-domeny" not in katalogi_tekst


# --- instrukcja serwera i test instalacji ------------------------------------------------------------

INSTRUKCJA = REPO / "docs" / "INSTALACJA-SERWERA.md"
TEST_INSTALACJI = REPO / ".github" / "workflows" / "serwer.yml"


def _bloki_bash(tekst: str) -> list[list[str]]:
    return [
        [linia.strip() for linia in blok.splitlines() if linia.strip() and not linia.strip().startswith("#")]
        for blok in re.findall(r"^```bash\n(.*?)^```$", tekst, re.MULTILINE | re.DOTALL)
    ]


def test_kazde_polecenie_instrukcji_jest_w_tescie_instalacji():
    """Bloki `bash` instrukcji wykonuje test instalacji w tej samej kolejności, każde polecenie dosłownie we
    własnej linii (między nimi test ma własne kontrole). Polecenie zmienione, usunięte albo przestawione tylko
    w instrukcji albo tylko w teście czerwieni ten test."""
    bloki = _bloki_bash(INSTRUKCJA.read_bytes().decode("utf-8"))
    polecenia = [linia for blok in bloki for linia in blok]
    assert len(bloki) >= 10 and all(bloki), "instrukcja bez bloków bash albo z pustym blokiem"
    assert "bash /usr/local/src/eliczydlo/deploy/instaluj.sh /usr/local/src/eliczydlo" in polecenia
    linie_testu = iter(linia.strip() for linia in TEST_INSTALACJI.read_bytes().decode("utf-8").splitlines())
    for numer, polecenie in enumerate(polecenia):
        # `in` na iteratorze zużywa linie do pierwszego trafienia: następne polecenie szukane jest dalej.
        assert polecenie in linie_testu, (
            f"test instalacji nie wykonuje (albo wykonuje przed poprzednim) polecenia instrukcji: {polecenie!r}; "
            f"poprzednie: {polecenia[numer - 1] if numer else '-'!r}"
        )


def test_instrukcja_bez_innych_blokow_kodu_niz_bash_i_sh():
    """Blok bez języka albo w innym języku wymknąłby się kontroli powyżej."""
    tekst = INSTRUKCJA.read_bytes().decode("utf-8")
    jezyki = re.findall(r"^```(\S*)$", tekst, re.MULTILINE)
    otwierajace = jezyki[0::2]
    assert len(jezyki) % 2 == 0
    assert set(otwierajace) <= {"bash", "sh"}, otwierajace
    assert not any(jezyki[1::2]), "blok zamknięty z językiem"


def test_test_instalacji_na_czystym_ubuntu_po_kazdej_zmianie_wdrozenia():
    tekst = TEST_INSTALACJI.read_bytes().decode("utf-8")
    assert "runs-on: ubuntu-24.04" in tekst
    assert "    branches: [main]" in tekst
    assert "  workflow_dispatch:" in tekst
    for sciezka in ("deploy/**", "docs/INSTALACJA-SERWERA.md", "src/eliczydlo/**", ".github/workflows/serwer.yml"):
        assert f"      - {sciezka}\n" in tekst, sciezka


SCIEZKA_CONFIGU_SERWERA = "/var/lib/eliczydlo/config.toml"


def test_przejscie_na_prod_zmienia_tylko_srodowisko_ksef(tmp_path):
    """Polecenie `sed` z instrukcji przejścia na produkcję, wykonane na kopii configu serwera, zmienia dokładnie
    jedną linię: `[ksef] srodowisko_domyslne`. `[jpk] srodowisko_domyslne` (bramka JPK) zostaje na `test`."""
    import tomllib

    polecenia = [linia for blok in _bloki_bash(INSTRUKCJA.read_bytes().decode("utf-8")) for linia in blok]
    (sed,) = [linia for linia in polecenia if linia.startswith("sed ") and "srodowisko_domyslne" in linia]
    wzor = DEPLOY / "config-serwer.toml"
    kopia = tmp_path / "config.toml"
    kopia.write_bytes(wzor.read_bytes())
    subprocess.run(shlex.split(sed.replace(SCIEZKA_CONFIGU_SERWERA, str(kopia))), check=True)
    przed = wzor.read_text(encoding="utf-8").splitlines()
    po = kopia.read_text(encoding="utf-8").splitlines()
    assert len(przed) == len(po)
    zmienione = [(a, b) for a, b in zip(przed, po) if a != b]
    assert zmienione == [('srodowisko_domyslne = "test"', 'srodowisko_domyslne = "prod"')]
    konfig = tomllib.loads(kopia.read_text(encoding="utf-8"))
    assert konfig["ksef"]["srodowisko_domyslne"] == "prod"
    assert konfig["jpk"]["srodowisko_domyslne"] == "test"


# --- dostęp okna z laptopa przez ssh: `eliczydlo zdalnie` ---

SLICE_ZDALNE = "eliczydlo-zdalne.slice"


def _rozmiar(wartosc: str) -> int:
    mnoznik = {"K": 1024, "M": 1024**2, "G": 1024**3}
    return int(wartosc[:-1]) * mnoznik[wartosc[-1]] if wartosc[-1] in mnoznik else int(wartosc)


def _uruchom_wrapper(tmp_path: Path, argumenty: list[str], srodowisko: dict[str, str] | None = None):
    """Wrapper z podstawionymi `id` (root) i `systemd-run` (zapisuje argumenty, jedno słowo na linię)."""
    import os
    import subprocess

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    zapis = tmp_path / "argumenty.txt"
    (bin_ / "id").write_text("#!/bin/sh\necho 0\n")
    (bin_ / "systemd-run").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {zapis}\nenv > {tmp_path / "env.txt"}\n')
    for plik in bin_.iterdir():
        plik.chmod(0o755)
    srodowisko = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", **(srodowisko or {})}
    wynik = subprocess.run(
        ["bash", str(DEPLOY / "bin" / "eliczydlo"), *argumenty],
        env=srodowisko,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    slowa = zapis.read_text().splitlines() if zapis.exists() else None
    return wynik, slowa


def test_zdalnie_dostaje_limity_czasu_i_slice_oraz_pipe(tmp_path):
    wynik, slowa = _uruchom_wrapper(tmp_path, ["zdalnie"])
    assert wynik.returncode == 0, wynik.stderr
    assert slowa is not None
    pary = [(slowa[i + 1].split("=", 1)[0], slowa[i + 1]) for i, s in enumerate(slowa) if s == "-p"]
    wlasciwosci = [p for _, p in pary]
    assert "RuntimeMaxSec=15min" in wlasciwosci
    assert "TimeoutStopSec=10s" in wlasciwosci
    assert f"Slice={SLICE_ZDALNE}" in wlasciwosci
    assert "--pipe" in slowa and "--pty" not in slowa
    assert slowa[-2:] == [PYTHON_VENV, "zdalnie"]


def test_zdalnie_odmawia_argumentow_i_nie_uruchamia_jednostki(tmp_path):
    wynik, slowa = _uruchom_wrapper(tmp_path, ["zdalnie", "kpir", "status"])
    assert wynik.returncode == 2
    assert slowa is None


def test_zdalnie_ignoruje_ssh_original_command(tmp_path):
    wynik, slowa = _uruchom_wrapper(tmp_path, ["zdalnie"], {"SSH_ORIGINAL_COMMAND": "bash -i; echo PRZEMYT"})
    assert wynik.returncode == 0, wynik.stderr
    assert slowa is not None
    assert not any("PRZEMYT" in s or "bash" in s for s in slowa), slowa
    assert "SSH_ORIGINAL_COMMAND" not in (tmp_path / "env.txt").read_text()


def test_zwykle_polecenie_nie_dostaje_limitow_zdalnych(tmp_path):
    wynik, slowa = _uruchom_wrapper(tmp_path, ["kpir", "status"])
    assert wynik.returncode == 0, wynik.stderr
    assert slowa is not None
    tekst = "\n".join(slowa)
    assert "RuntimeMaxSec" not in tekst and SLICE_ZDALNE not in tekst
    assert slowa[-3:] == [PYTHON_VENV, "kpir", "status"]


def test_slice_zdalne_ogranicza_sume_wywolan():
    """Slice musi mieścić co najmniej jedno wywołanie i dawać wspólny sufit pamięci, zadań i dysku."""
    plik = SYSTEMD / SLICE_ZDALNE
    sekcja = dict(_sekcje(plik)["Slice"])
    cli = dict(_service("eliczydlo-cli@.service"))
    assert _rozmiar(sekcja["MemoryMax"]) >= _rozmiar(cli["MemoryMax"])
    assert _rozmiar(sekcja["MemoryMax"]) <= 2 * _rozmiar(cli["MemoryMax"])
    assert sekcja["MemorySwapMax"] == "0"
    assert int(cli["TasksMax"]) <= int(sekcja["TasksMax"]) <= 4 * int(cli["TasksMax"])
    assert int(sekcja["CPUWeight"]) <= int(cli["CPUWeight"])
    assert int(sekcja["IOWeight"]) <= int(cli["IOWeight"])
    assert "Service" not in _sekcje(plik)


def test_instalator_kopiuje_wszystkie_pliki_systemd_i_weryfikuje_slice():
    tekst = (DEPLOY / "instaluj.sh").read_bytes().decode("utf-8")
    assert 'for u in "$repo"/deploy/systemd/*; do' in tekst
    assert '*) zainstaluj_plik "$u" "$UNITY/$nazwa" 0644' in tekst
    assert "systemd-analyze verify $nazwy" in tekst


def test_wydanie_serwera_czeka_na_zielony_tests_yml_dla_tego_commita():
    """Ta sama bramka co w `instalator-windows.yml`: tag nie uruchamia `tests.yml`,
    więc zadanie `wydanie` w `serwer.yml` sprawdza wynik tego biegu dla dokładnie tego commita.

    MUTACJA-DOWOD: usunięcie bramki z zadania `wydanie` czerwieni ten test."""
    wydanie = TEST_INSTALACJI.read_text(encoding="utf-8").split("\n  wydanie:\n", 1)[1]
    assert "actions: read" in wydanie.split("    steps:", 1)[0]
    assert wydanie.index("tests.yml/runs?head_sha=$GITHUB_SHA") < wydanie.index(
        "- name: Pobranie repozytorium"
    )


def test_odinstalowanie_zatrzymuje_slice_przed_usunieciem_jednostek():
    tekst = (DEPLOY / "instaluj.sh").read_bytes().decode("utf-8")
    odinstaluj = tekst.split("\nodinstaluj() {\n", 1)[1].split("\n}\n", 1)[0]
    zatrzymanie = odinstaluj.index("systemctl stop 'eliczydlo-*.slice'")
    assert zatrzymanie < odinstaluj.index('rm -rf "$UNITY"/eliczydlo-*')
    assert SLICE_ZDALNE.startswith("eliczydlo-") and SLICE_ZDALNE.endswith(".slice")


def test_slice_rodzica_obniza_cala_galaz_zdalna_wobec_system_slice():
    """Wagi działają tylko między rodzeństwem. `eliczydlo-zdalne.slice` jest dzieckiem `eliczydlo.slice`,
    a bez pliku rodzica systemd tworzy go z wagą 100 i gałąź zdalna dzieli procesor z `system.slice` po połowie.
    Ręcznie, przy pełnym obciążeniu: 100 / (100 + 100) = 50 % bez pliku, 20 / (20 + 100) ≈ 16,7 % z wagą 20."""
    assert SLICE_ZDALNE.removesuffix("-zdalne.slice") + ".slice" == "eliczydlo.slice"
    rodzic = _sekcje(SYSTEMD / "eliczydlo.slice")
    sekcja = dict(rodzic["Slice"])
    assert sekcja["CPUWeight"] == "20"
    assert sekcja["IOWeight"] == "20"
    assert "Service" not in rodzic


def test_odinstalowanie_zabiera_tez_slice_rodzica():
    tekst = (DEPLOY / "instaluj.sh").read_bytes().decode("utf-8")
    odinstaluj = tekst.split("\nodinstaluj() {\n", 1)[1].split("\n}\n", 1)[0]
    zatrzymanie = odinstaluj.index("systemctl stop 'eliczydlo-*.slice' eliczydlo.slice")
    assert zatrzymanie < odinstaluj.index('rm -rf "$UNITY"/eliczydlo-*')
    assert '"$UNITY"/eliczydlo.slice' in odinstaluj[zatrzymanie:]


# Wzorce nie mogą pasować do samych siebie, bo skan obejmuje też ten plik.
_WZORCE_KLUCZY = (
    r"AAAAC3NzaC1lZDI1NTE5[A-Za-z0-9+/]{20,}",  # Ed25519
    r"AAAAB3NzaC1yc2E[A-Za-z0-9+/]{20,}",  # RSA
    r"AAAAE2VjZHNhLXNoYTIt[A-Za-z0-9+/]{20,}",  # ECDSA
    r"sk-(?:ssh-ed25519|ecdsa-sha2-nistp256)@openssh\.com",  # klucze sprzętowe
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----",  # PEM: RSA, EC, DSA, OPENSSH, ENCRYPTED, bez przymiotnika
    r"PuTTY-User-Key-Fil[e]",  # PPK
)


def test_deploy_i_ten_plik_nie_zawieraja_prawdziwego_klucza():
    pliki = [p for p in DEPLOY.rglob("*") if p.is_file()] + [Path(__file__)]
    assert len(pliki) > 20
    for plik in pliki:
        tekst = plik.read_bytes().decode("utf-8", errors="replace")
        for wzorzec in _WZORCE_KLUCZY:
            assert not re.search(wzorzec, tekst), (str(plik), wzorzec)


# --- instrukcje dostępu okna: punkt 10 INSTALACJA-SERWERA.md i INSTALACJA-WINDOWS.md ----------------------

INSTRUKCJA_WINDOWS = REPO / "docs" / "INSTALACJA-WINDOWS.md"
KOMENTARZ_KLUCZA_OKNA = "eliczydlo-okno"


def _sekcja(sciezka: Path, naglowek: str) -> str:
    """Treść od `naglowek` do następnego nagłówka tego samego albo wyższego poziomu."""
    tekst = sciezka.read_bytes().decode("utf-8")
    assert tekst.count(f"\n{naglowek}\n") == 1, naglowek
    poziom = naglowek.split(" ", 1)[0]
    reszta = tekst.split(f"\n{naglowek}\n", 1)[1]
    koniec = re.search(rf"^#{{1,{len(poziom)}}} ", reszta, re.MULTILINE)
    return reszta[: koniec.start()] if koniec else reszta


def _sekcja_serwera() -> str:
    return _sekcja(INSTRUKCJA, "## 10. Okno na Windows z księgą na tym serwerze")


def _sekcja_windows() -> str:
    return _sekcja(INSTRUKCJA_WINDOWS, "## Praca z księgą na serwerze")


def _bloki(tekst: str, jezyk: str) -> list[str]:
    return re.findall(rf"^```{jezyk}\n(.*?)^```$", tekst, re.MULTILINE | re.DOTALL)


def test_wpis_klucza_okna_uruchamia_wylacznie_zdalnie_i_jest_w_tescie_instalacji():
    polecenia = [linia for blok in _bloki_bash(_sekcja_serwera()) for linia in blok]
    dopisania = [linia for linia in polecenia if ">> ~root/.ssh/authorized_keys" in linia]
    assert len(dopisania) == 1, dopisania
    wpis = dopisania[0]
    format_wpisu = shlex.split(wpis)[1]
    opcje, reszta = format_wpisu.rsplit(" ", 1)
    # Same opcje `restrict` i `command=` na wrapper: każda dopisana opcja cofa część `restrict`.
    assert opcje == 'restrict,command="/usr/local/bin/eliczydlo zdalnie"'
    assert reszta == "%s\\n" and '"$KLUCZ_OKNA"' in wpis
    assert "/usr/local/bin/eliczydlo" in (DEPLOY / "instaluj.sh").read_bytes().decode("utf-8")
    # Linia klucza z bloku `sh`: zaślepka Ed25519 z komentarzem, po którym działa wycofanie.
    (klucz_okna,) = re.findall(r"^KLUCZ_OKNA='([^']*)'$", _sekcja_serwera(), re.MULTILINE)
    typ, klucz, komentarz = klucz_okna.split(" ")
    assert typ == "ssh-ed25519" and klucz.startswith("AAAA...") and "KLUCZ_PUBLICZNY" in klucz
    assert komentarz == KOMENTARZ_KLUCZA_OKNA
    assert f"sed -i '/ {KOMENTARZ_KLUCZA_OKNA}$/d' ~root/.ssh/authorized_keys" in polecenia
    assert f"grep -c ' {KOMENTARZ_KLUCZA_OKNA}$' ~root/.ssh/authorized_keys" in polecenia
    # Ten sam komentarz nadaje para kluczy z instrukcji Windows i z testu instalacji.
    assert f'-C "{KOMENTARZ_KLUCZA_OKNA}"' in _sekcja_windows()
    assert f"-C {KOMENTARZ_KLUCZA_OKNA} " in TEST_INSTALACJI.read_bytes().decode("utf-8")


def test_zadanie_wersja_w_instrukcjach_jest_ksztaltu_z_kodeka():
    import json

    from eliczydlo.klienci import zdalne_kodek

    tresc = json.dumps(zdalne_kodek.zakoduj({"op": "wersja"}), separators=(",", ":"))
    assert tresc == '{"$t":"dict","v":[["op","wersja"]]}'
    polecenia = [linia for blok in _bloki_bash(_sekcja_serwera()) for linia in blok]
    assert f"printf '%s\\n' '{tresc}' | eliczydlo zdalnie" in polecenia
    assert f"`'{tresc}' \\| ssh eliczydlo-okno`" in _sekcja_windows()


def test_limity_okna_w_instrukcji_i_tescie_sa_z_jednostki_i_wrappera():
    sekcja = dict(_sekcje(SYSTEMD / SLICE_ZDALNE)["Slice"])
    pamiec, zadania = _rozmiar(sekcja["MemoryMax"]), int(sekcja["TasksMax"])
    tekst = _sekcja_serwera()
    test_instalacji = TEST_INSTALACJI.read_bytes().decode("utf-8")
    assert f"`MemoryMax={pamiec}`" in tekst and f"`TasksMax={zadania}`" in tekst
    assert f"`MemoryMax={sekcja['MemoryMax']}`" in tekst
    assert f"grep -qx 'MemoryMax={pamiec}'" in test_instalacji
    assert f"grep -qx 'TasksMax={zadania}'" in test_instalacji
    wrapper = (DEPLOY / "bin" / "eliczydlo").read_bytes().decode("utf-8")
    for wlasciwosc in re.findall(r"`((?:RuntimeMaxSec|TimeoutStopSec)=[^`]+)`", tekst):
        assert wlasciwosc in wrapper, wlasciwosc
    assert "RuntimeMaxSec=" in tekst and "TimeoutStopSec=" in tekst


def test_sekcja_zdalny_w_instrukcji_windows_zgadza_sie_z_programem_i_aliasem():
    import tomllib

    tekst = _sekcja_windows()
    (blok_toml,) = _bloki(tekst, "toml")
    zdalny = tomllib.loads(blok_toml)["zdalny"]
    assert tuple(zdalny) == sesja.KLUCZE_ZDALNY
    assert all(isinstance(w, str) and w.strip() for w in zdalny.values())
    # Polecenie configu to polecenie z wpisu klucza na serwerze.
    assert f'command="/usr/local/bin/{zdalny["polecenie"]}"' in _sekcja_serwera()
    (blok_ssh,) = _bloki(tekst, "text")
    ustawienia = dict(linia.split(None, 1) for linia in blok_ssh.splitlines() if linia.strip())
    assert ustawienia["Host"] == zdalny["host"]
    assert ustawienia["User"] == "root"
    assert ustawienia["IdentitiesOnly"] == "yes" and ustawienia["ClearAllForwardings"] == "yes"
    assert ustawienia["RequestTTY"] == "no"
    plik_klucza = ustawienia["IdentityFile"].rsplit("/", 1)[1]
    assert f'-f "$env:USERPROFILE\\.ssh\\{plik_klucza}"' in tekst
    assert f'ssh-add -d "$env:USERPROFILE\\.ssh\\{plik_klucza}"' in tekst


def test_procedura_dostepu_okna_ma_odcisk_odbior_i_wycofanie():
    serwer, windows = _sekcja_serwera(), _sekcja_windows()
    for fraza in (
        "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub",
        "acceptenv",
        "permituserenvironment",
        "BASH_ENV",
        "**Wycofanie dostępu**",
        f"systemctl stop {SLICE_ZDALNE}",
        "INSTALACJA-WINDOWS.md",
    ):
        assert fraza in serwer, fraza
    for fraza in (
        "ssh-keygen -t ED25519",
        "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub",
        "ssh -tt eliczydlo-okno",
        "-o ClearAllForwardings=no -o ExitOnForwardFailure=yes -R ",
        "### 6. Wycofanie",
        "INSTALACJA-SERWERA.md",
    ):
        assert fraza in windows, fraza


# --- instalacja venv bramki z commita (uwaga C272#5) ------------------------------------------------


def _wlasciwosci_instalacji_bramki() -> dict[str, str]:
    """Pary `-p Klucz=Wartość` z tablicy `instalacja=(systemd-run ...)` w `bramka_serwer.sh`."""
    tekst = (DEPLOY / "bramka_serwer.sh").read_bytes().decode("utf-8")
    blok = re.search(r"instalacja=\((.*?)\)\n", tekst, re.S)
    assert blok, "bramka_serwer.sh: brak tablicy instalacja=(systemd-run ...)"
    slowa = shlex.split(blok.group(1))
    pary = [slowa[i + 1].split("=", 1) for i, s in enumerate(slowa) if s == "-p"]
    return {klucz: wartosc for klucz, wartosc in pary}


def test_sprawdzenie_pyside6_i_znacznik_gotowe_nie_biegna_jako_root():
    """Venv należy do eliczydlo, a backend budowania z commita może do niego pisać. Root więc nie uruchamia z niego
    pythona (sprawdzenie PySide6) ani nie tworzy znacznika `.gotowe` w tym katalogu: obie czynności idą przez `instalacja`
    (jako eliczydlo) albo przez `runuser -u eliczydlo`. Tablica `instalacja` jest zdefiniowana przed `if` z budową venv,
    bo sprawdzenie działa także wtedy, gdy venv już istnieje."""
    tekst = (DEPLOY / "bramka_serwer.sh").read_text(encoding="utf-8")
    assert tekst.index("instalacja=(") < tekst.index('if [ ! -f "$venv/.gotowe" ]')
    assert '"${instalacja[@]}" "$venv/bin/python" -c \'import PySide6\'' in tekst
    assert 'runuser -u eliczydlo -- touch "$venv/.gotowe"' in tekst
    for wiersz in tekst.splitlines():
        assert not (wiersz.lstrip().startswith("touch") or "\"$venv/bin/python\" -c 'import PySide6'" in wiersz and "instalacja" not in wiersz), wiersz


def test_log_bramki_zapisuje_i_czyta_uzytkownik_eliczydlo_a_root_nie_dotyka_sciezki_logu():
    """Log biegu zapisuje `tee` i czyta `grep` jako eliczydlo, który ma prawo zapisu w swoim katalogu. Gdyby robił to
    root, podłożone przez eliczydlo dowiązanie `$log` kierowałoby zapis (i `chown` roota) na dowolny plik. Dlatego
    nie ma `chown` roota na `$log`, a potok idzie przez `runuser -u eliczydlo`."""
    tekst = (DEPLOY / "bramka_serwer.sh").read_text(encoding="utf-8")
    assert '2>&1 | runuser -u eliczydlo -- tee "$log"' in tekst
    assert 'runuser -u eliczydlo -- grep -Eo' in tekst
    assert 'chown eliczydlo:eliczydlo "$log"' not in tekst
    assert '| tee "$log"' not in tekst


def test_instalacja_venv_bramki_biegnie_jako_eliczydlo_w_izolacji():
    """`pip install -e` uruchamia backend budowania z commita, więc ten krok idzie jak bieg: jako
    eliczydlo, z tymi samymi ukryciami (`InaccessiblePaths`), nie jako root. Sieć zostaje tylko na czas
    instalacji, a bieg ma `PrivateNetwork`. Tablica `instalacja` to jedna definicja dla wszystkich kroków."""
    skrypt = DEPLOY / "bramka_serwer.sh"
    wiersz_edytowalny = next(
        linia for linia in skrypt.read_bytes().decode("utf-8").splitlines() if '--no-deps -e "$repo/src"' in linia
    )
    assert wiersz_edytowalny.lstrip().startswith('"${instalacja[@]}"'), wiersz_edytowalny
    instalacja = _wlasciwosci_instalacji_bramki()
    bieg = dict(_wlasciwosci_z_bloku(skrypt, "\nsystemd-run "))
    assert instalacja["User"] == "eliczydlo" and instalacja["Group"] == "eliczydlo"
    assert instalacja["InaccessiblePaths"] == bieg["InaccessiblePaths"]
    assert "PrivateNetwork" not in instalacja


def test_powrot_po_migracji_wraca_do_starszego_commita_i_instaluje_go():
    """Krok 14 testu instalacji: po próbnej aktualizacji z migracją (tabela `proba_powrotu`, której starsza wersja nie
    zna) wraca do poprzedniego commita, instaluje go ponownie i odtwarza bazę ze zrzutu sprzed migracji, który robi
    `serwis migruj`. Sam przywrót bazy bez `git checkout` i `instaluj.sh` zostawiłby starą wersję na nowej bazie."""
    tekst = TEST_INSTALACJI.read_text(encoding="utf-8")
    krok = tekst.split('name: "14. ', 1)[1].split('name: "15. ', 1)[0]
    assert 'git -C /usr/local/src/eliczydlo checkout -q "$poprzedni"' in krok
    assert krok.index('checkout -q "$poprzedni"') < krok.index("instaluj.sh", krok.index('checkout -q "$poprzedni"'))
    assert "eliczydlo serwis migruj" in krok
    assert "proba_powrotu" in krok
    assert krok.index("eliczydlo serwis migruj") < krok.index("install -o eliczydlo")
    # Powrót przywraca config sprzed aktualizacji i zrzut wskazany przez wyjście `serwis migruj`, nie zgadywany z katalogu.
    assert "/root/config-przed-aktualizacja.toml" in krok
    assert "Zrzut sprzed migracji" in krok and "/root/migracja-aktualizacja.txt" in krok


def test_kwota_przychodu_za_rok_wysylki_jest_w_szablonie_pusta_i_nazwana():
    """Wysyłka w 2026 r. czyta `kwota_przychodu_2024`, w 2027 r. `kwota_przychodu_2025` (wywołanie z rokiem PIT,
    czyli rokiem składania minus 2, jak w `jpk/metadane.py`). Oba klucze są we wzorze puste, więc odmowa programu
    wymienia dokładnie ten klucz."""
    cfg = core_config.wczytaj(sciezka_config=DEPLOY / "config-serwer.toml")
    with pytest.raises(core_config.KonfiguracjaError, match="kwota_przychodu_2024"):
        cfg.kwota_przychodu_za_rok(2024)
    with pytest.raises(core_config.KonfiguracjaError, match="kwota_przychodu_2025"):
        cfg.kwota_przychodu_za_rok(2025)


def test_aktualizacja_startuje_tylko_jednostki_z_listy_zatrzymanych():
    """Start po aktualizacji i po powrocie bierze jednostki z linii, którą `instaluj.sh` drukuje w chwili zatrzymania,
    a nie z podsumowania na końcu: przy porażce w środku podsumowania nie ma. Wynik jest dopisywany, więc ponowienie
    nie kasuje listy. Stała lista nazw wystartowałaby to, co przed aktualizacją nie działało."""
    sekcja = _sekcja(INSTRUKCJA, "## Aktualizacja")
    linia = "zatrzymuję na czas podmiany kodu:"
    assert f'info "{linia}$aktywne"' in (DEPLOY / "instaluj.sh").read_text(encoding="utf-8")
    assert sekcja.count(f"sed -n 's/^instaluj.sh: {linia}//p' /root/instaluj-aktualizacja.txt") == 2
    assert "tee -a /root/instaluj-aktualizacja.txt" in sekcja
    assert "tee /root/instaluj-aktualizacja.txt" not in sekcja
    assert "systemctl start eliczydlo-" not in sekcja


# --- wydanie przejściowe (krok 17): nowa strona i zadania firm NOWA ----------------------------


def test_strona_bez_sieci_i_z_kluczami_jak_web():
    strona = _service("eliczydlo-strona.service")
    klucze = dict(strona)
    assert klucze["PrivateNetwork"] == "yes"
    assert klucze["IPAddressDeny"] == "any"
    assert klucze["RestrictAddressFamilies"] == "AF_UNIX"
    assert not any(k == "NetworkNamespacePath" for k, _ in strona)
    assert [v.split(":", 1)[0] for k, v in strona if k == "LoadCredentialEncrypted"] == [
        "totp_klucz",
        "sesja_klucz",
    ]
    assert klucze["ExecStart"] == (
        f"{PYTHON_VENV} -m uvicorn --factory eliczydlo.strona.aplikacja:utworz_serwerowa "
        "--uds /run/eliczydlo-sock/strona.sock --workers 1 --no-server-header --no-access-log "
        "--timeout-graceful-shutdown 5"
    )


def test_strona_startuje_po_web_bo_web_zaklada_katalog_gniazda():
    unit = _sekcje(SYSTEMD / "eliczydlo-strona.service")["Unit"]
    assert ("Wants", "eliczydlo-web.service") in unit
    assert ("After", "eliczydlo-web.service") in unit
    assert ("RuntimeDirectory", "eliczydlo-sock") not in _service("eliczydlo-strona.service")


def test_zadania_to_worker_z_innym_poleceniem():
    zadania = _service("eliczydlo-zadania.service")
    assert dict(zadania)["ExecStart"] == f"{PYTHON_VENV} -m eliczydlo.wejscie_cli zadania"
    assert _bez(zadania, {"ExecStart"}) == _bez(_service("eliczydlo-worker.service"), {"ExecStart"})


def test_instalator_zadania_dostaja_poswiadczenia_i_sprawdza_strone_przed_zatrzymaniem():
    tekst = (DEPLOY / "instaluj.sh").read_bytes().decode("utf-8")
    assert 'zapisz_dropin eliczydlo-zadania.service "$worker"' in tekst
    assert "find szablony statyczne -type f" in tekst
    # Brak pliku w kole zatrzymuje instalację, zanim zatrzyma usługi i przestawi dowiązanie `venv`.
    assert tekst.index("koło bez plików nowej strony") < tekst.index("\t\tzatrzymaj_aktywne\n")


def test_nowe_przez_strone_na_gniezdzie_strony_bez_handle():
    tekst = (DEPLOY / "caddy" / "eliczydlo.caddy").read_bytes().decode("utf-8")
    aktywne = [l.strip() for l in tekst.splitlines() if l.strip() and not l.strip().startswith("#")]
    nowe = aktywne[aktywne.index("nowe.eliczydlo.kowalski.example {") :]
    assert "reverse_proxy unix//run/eliczydlo-sock/strona.sock {" in nowe
    assert not any(l.startswith("handle") or "web.sock" in l for l in nowe)
    assert "?Content-Security-Policy \"default-src 'self'\"" in nowe
    assert "max_size 12MiB" in nowe


def test_strona_w_configu_serwera_dzieli_konta_z_web():
    import tomllib

    from eliczydlo.strona.logowanie.ustawienia import czytaj_sekcje_strona

    surowy = tomllib.loads((DEPLOY / "config-serwer.toml").read_text(encoding="utf-8"))
    strona, web = surowy["strona"], surowy["web"]
    assert strona["baza_kont"] == web["baza_kont"]
    assert strona["rp_id"] == web["rp_id"]
    host = urlsplit(strona["origin"]).hostname
    assert host == f"nowe.{web['rp_id']}"
    # Przeglądarka wchodzi na `nowe.` pod tym samym adresem, który Caddy kieruje do strony.
    caddy = (DEPLOY / "caddy" / "eliczydlo.caddy").read_text(encoding="utf-8")
    assert f"\n{host} {{\n" in caddy
    assert czytaj_sekcje_strona(DEPLOY / "config-serwer.toml").rp_id == web["rp_id"]

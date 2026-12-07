"""Metadane wysyłki JPK: dokument InitUpload i dane autoryzujące.

Dwa dokumenty XML budowane tu przechodzą przez bramkę e-Dokumenty MF:

1. ``InitUpload`` (schemat MF ``http://e-dokumenty.mf.gov.pl``, wersja
   ``01.02.01.20160617``) — metadane sesji wysyłki: rodzaj dokumentu,
   klucz AES zaszyfrowany RSA (``EncryptionKey``), opis pliku JPK
   (kod formularza, rozmiar, SHA-256) i opis zaszyfrowanej części (MD5,
   rozmiar). Kształt elementów i atrybutów jest wiążący — schemy nie
   wolno „ulepszać"; porównanie z oficjalnymi przykładami MF
   (``initupload-jpk_v7m-3.xml``, ``initupload_jpk_v7m_v1-2e.xml`` z
   Plików do pobrania strony JPK_VAT podatki.gov.pl) pilnują testy.

2. ``DaneAutoryzujace`` (schemat ``SIG-2008_v2-0``, przestrzeń
   ``http://e-deklaracje.mf.gov.pl/Repozytorium/Definicje/Podpis/``) —
   autoryzacja osoby fizycznej: NIP, imię, nazwisko, data urodzenia i
   kwota przychodu z zeznania za rok o dwa lata wcześniejszy niż rok
   wysyłki (na 2026 r. zeznanie za 2024). Dokument idzie do elementu
   ``AuthData`` zaszyfrowany tym samym kluczem AES i tym samym IV co
   część JPK — wyraźnie tak stanowi dokumentacja schemy InitUpload.

Kolejność elementów w obu dokumentach jest kolejnością sekwencji schemy:
serializer tu celowo nie sortuje ani nie przestawia.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

from eliczydlo.bledy import KonfiguracjaError, VatJpkError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import szyfrowanie

#: Przestrzeń nazw dokumentu InitUpload wydana przez MF. Elementy są
#: budowane bez prefiksów, a przestrzeń idzie atrybutem ``xmlns`` na
#: korzeniu — dokładnie taki kształt (przestrzeń domyślna, bez ns0:)
#: mają oficjalne przykłady MF i taki kształt przyjmuje walidator.
INIT_NS = "http://e-dokumenty.mf.gov.pl"

#: Przestrzeń nazw dokumentu DaneAutoryzujace (SIG-2008_v2-0).
SIG_NS = "http://e-deklaracje.mf.gov.pl/Repozytorium/Definicje/Podpis/"

#: Wersja schematu InitUpload — element ``Version`` jest `fixed` w schemie.
WERSJA_INIT_UPLOAD = "01.02.01.20160617"

#: Rodzaj dokumentu w InitUpload: ``JPK`` (cykliczne) albo ``JPKAH``
#: (doraźne, na żądanie organu). Program wysyła wyłącznie cykliczne.
RODZAJ_DOKUMENTU = "JPK"

_DEKLARACJA_XML = b'<?xml version="1.0" encoding="UTF-8"?>\n'


def _dokument(root: ET.Element) -> bytes:
    """Serializacja z deklaracją XML w cudzysłowach podwójnych.

    Serializatory bibliotek wypisują deklarację w apostrofach
    (``version='1.0'``), a odrzucenia bramki opisywane przez integratorów
    wskazywały na wrażliwość parsera MF na ten kształt w dokumencie
    autoryzującym; deklaracja pisana tu ręcznie jest tańsza niż
    diagnozowanie tego na środowisku urzędu."""
    ciało = ET.tostring(root, encoding="utf-8")
    return _DEKLARACJA_XML + ciało


@dataclass(frozen=True)
class DaneAutoryzujace:
    """Osoba fizyczna autoryzująca wysyłkę (dokument SIG-2008_v2-0)."""

    nip: str
    imie_pierwsze: str
    nazwisko: str
    data_urodzenia: date
    #: Kwota przychodu z zeznania za rok N-2 jako napis przepisany
    #: z PIT-u (np. ``"24500.00"``); program jej nie liczy.
    kwota: str

    def __repr__(self) -> str:
        # Te same pola co w `edeklaracje.bramka.DaneAutoryzujace`: NIP,
        # imię, nazwisko, data urodzenia i kwota są danymi osobowymi z
        # PIT-u, więc wyjątki, logi i kodek okna zdalnego dostają samą
        # nazwę obiektu, nigdy wartości.
        return "DaneAutoryzujace(***)"

    def __str__(self) -> str:
        return "DaneAutoryzujace(***)"

    def xml(self) -> bytes:
        """Dokument DaneAutoryzujace zgodny z SIG-2008_v2-0.

        Pola idzieją dokładnie tak, jak zostały przepisane: kwota jest
        sprawdzana (format, nieuijemność, co najwyżej 2 miejsca
        dziesiętne), ale NIE jest przeliczana ani doprecyzowywana ponad
        wymagany schemą zapis dwufrakcyjny. Kolejność elementów to
        sekwencja schemy: NIP, ImiePierwsze, Nazwisko, DataUrodzenia,
        Kwota."""
        if not self.nip.strip():
            raise KonfiguracjaError(
                "Brak NIP-u do danych autoryzujących — config.toml [firma] "
                "nip jest pusty.", kod="konfiguracja.firma_nip"
            )
        imie = self.imie_pierwsze.strip()
        nazwisko = self.nazwisko.strip()
        # Ograniczenia długości ze schemy SIG-2008_v2-0; nadmiar odrzucamy
        # PRZED wysyłką, bo bramka odmówi dopiero po utworzeniu sesji.
        if not imie or len(imie) > 30:
            raise KonfiguracjaError(
                f"Imię {imie!r} nie mieści się w polu ImiePierwsze schemy "
                "SIG-2008_v2-0 (1-30 znaków po usunięciu spacji z brzegów). "
                "Popraw config.toml [podatnik] imie.", kod="konfiguracja.podatnik_imie"
            )
        if not nazwisko or len(nazwisko) > 81:
            raise KonfiguracjaError(
                f"Nazwisko {nazwisko!r} nie mieści się w polu Nazwisko schemy "
                "SIG-2008_v2-0 (1-81 znaków). Popraw config.toml [podatnik] "
                "nazwisko.", kod="konfiguracja.podatnik_nazwisko"
            )
        if self.data_urodzenia < date(1900, 1, 1):
            raise KonfiguracjaError(
                f"Data urodzenia {self.data_urodzenia.isoformat()} jest "
                "przed dolną granicą schemy SIG-2008_v2-0 (1900-01-01). "
                "Popraw config.toml [podatnik] data_urodzenia.",
                kod="konfiguracja.podatnik_data_urodzenia",
            )
        kwota = _kwota_do_xml(self.kwota)

        root = ET.Element("DaneAutoryzujace", {"xmlns": SIG_NS})
        ET.SubElement(root, "NIP").text = self.nip.strip()
        ET.SubElement(root, "ImiePierwsze").text = imie
        ET.SubElement(root, "Nazwisko").text = nazwisko
        ET.SubElement(root, "DataUrodzenia").text = (
            self.data_urodzenia.isoformat()
        )
        ET.SubElement(root, "Kwota").text = kwota
        return _dokument(root)


def _kwota_do_xml(kwota: str) -> str:
    """Kwota przepisana z PIT-u w zapisie wymaganym przez schemę
    (``xs:decimal``, 2 miejsca dziesiętne, nieujemna, co najwyżej
    16 cyfr łącznie)."""
    napis = kwota.strip()
    try:
        wartość = Decimal(napis)
    except InvalidOperation:
        raise KonfiguracjaError(
            f"Kwota przychodu do danych autoryzujących {kwota!r} nie jest "
            "liczbą. Przepisz ją z zeznania PIT dokładnie, w formacie z "
            "kropką (np. \"24500.00\").", kod="konfiguracja.kwota_przychodu_zly_format"
        ) from None
    if wartość < 0:
        raise KonfiguracjaError(
            f"Kwota przychodu do danych autoryzujących {napis} jest "
            "ujemna — przychód z zeznania nie może być ujemny. Sprawdź "
            "przepisany wpis w config.toml.", kod="konfiguracja.kwota_przychodu_ujemna"
        )
    wykładnik = wartość.as_tuple().exponent
    if not isinstance(wykładnik, int) or wykładnik < -2:
        raise KonfiguracjaError(
            f"Kwota przychodu do danych autoryzujących {napis} ma więcej "
            "niż 2 miejsca dziesiętne — schemy SIG-2008_v2-0 tego nie "
            "przyjmuje. Przepisz kwotę z zeznania bez dokładności groszowej "
            "poniżej grosza (np. \"24500.00\").",
            kod="konfiguracja.kwota_przychodu_zly_format",
        )
    cyfry = len(wartość.as_tuple().digits)
    if cyfry > 16:
        raise KonfiguracjaError(
            f"Kwota przychodu do danych autoryzujących {napis} ma więcej "
            "niż 16 cyfr — poza zakresem schemy SIG-2008_v2-0.",
            kod="konfiguracja.kwota_przychodu_zly_format",
        )
    # Zapis z dwoma miejscami dziesiętnymi, kropką i bez separators.
    return f"{wartość:.2f}"


def dane_autoryzujace_z_konfiguracji(cfg: Konfiguracja, rok_skladania: int) -> DaneAutoryzujace:
    """Dane autoryzujące osoby fizycznej z config.toml podmiotu.

    Kwota to przychód z zeznania za rok ``rok_skladania - 2`` — tak
    definiuje ją dokumentacja pola ``Kwota`` schemy SIG-2008_v2-0 („rok
    podatkowy, o dwa lata wcześniejszy niż rok, w którym jest składany
    dokument elektroniczny"). Program nie liczy tej kwoty: czyta ją z
    configu, a puste pole kończy się odmową z nazwą klucza."""
    return DaneAutoryzujace(
        nip=cfg.firma_nip,
        imie_pierwsze=cfg.podatnik_imie,
        nazwisko=cfg.podatnik_nazwisko,
        data_urodzenia=cfg.podatnik_data_urodzenia,
        kwota=cfg.kwota_przychodu_za_rok(rok_skladania - 2),
    )


def kod_formularza(xml: bytes) -> tuple[str, str, str]:
    """(treść, kodSystemowy, wersjaSchemy) z elementu ``KodFormularza``.

    Bramka porównuje te wartości z nagłówkiem deklaracji w pliku, więc
    kopiowane są wprost z XML, nie z configu. Brak elementu albo atrybutu
    to odmowa — plik JPK bez kompletnego nagłówka i tak zostanie
    odrzucony, ale dopiero po utworzeniu sesji wysyłki."""
    root = ET.fromstring(xml)
    element: ET.Element | None = None
    for potomek in root.iter():
        if potomek.tag.endswith("}KodFormularza") or potomek.tag == "KodFormularza":
            element = potomek
            break
    if element is None:
        raise VatJpkError(
            "Plik XML deklaracji nie ma elementu KodFormularza — nie da się "
            "z niego zbudować metadanych InitUpload (brak kodu formularza "
            "dla pola FormCode).", kod="jpk.metadane.brak_kod_formularza"
        )
    system = element.get("kodSystemowy", "")
    wersja = element.get("wersjaSchemy", "")
    treść = (element.text or "").strip()
    if not system or not wersja or not treść:
        raise VatJpkError(
            f"Element KodFormularza jest niekompletny (kodSystemowy={system!r}, "
            f"wersjaSchemy={wersja!r}, treść={treść!r}) — pola FormCode w "
            "InitUpload wymagają wszystkich trzech wartości z nagłówka JPK.",
            kod="jpk.metadane.niekompletny_kod_formularza",
        )
    return treść, system, wersja


@dataclass(frozen=True)
class MetadaneDokumentu:
    """Pola dokumentu z części ``DocumentList/Document`` InitUpload."""

    treść_form_code: str
    kod_systemowy: str
    wersja_schemy: str
    nazwa_pliku: str
    #: Rozmiar pliku XML deklaracji w bajtach. Od 15.01.2026 bramka
    #: waliduje to pole wobec rzeczywistego pliku (komunikat MF
    #: 28.11.2025), więc liczone jest z bajtów, nigdy przepisywane.
    rozmiar_xml: int
    hash_sha256: str


def init_upload_xml(
    *,
    metadane: MetadaneDokumentu,
    klucz_aes_zaszyfrowany_b64: str,
    iv_b64: str,
    czesci: list[tuple[str, int, str]],
    auth_data_b64: str | None,
) -> bytes:
    """Dokument InitUpload według schemy MF (element po elemencie).

    ``czesci`` to lista (nazwa_pliku_czesci, rozmiar, md5_b64) w kolejności
    numerów porządkowych. ``auth_data_b64`` to zaszyfrowany dokument
    DaneAutoryzujace albo ``None`` (przy drodze z podpisem zewnętrznym).
    Kolejność elementów: DocumentType, Version, EncryptionKey,
    DocumentList, AuthData — kolejność sekwencji schemy."""
    root = ET.Element("InitUpload", {"xmlns": INIT_NS})
    ET.SubElement(root, "DocumentType").text = RODZAJ_DOKUMENTU
    ET.SubElement(root, "Version").text = WERSJA_INIT_UPLOAD

    klucz = ET.SubElement(
        root,
        "EncryptionKey",
        {"algorithm": "RSA", "mode": "ECB", "padding": "PKCS#1", "encoding": "Base64"},
    )
    klucz.text = klucz_aes_zaszyfrowany_b64

    lista = ET.SubElement(root, "DocumentList")
    dokument = ET.SubElement(lista, "Document")
    form_code = ET.SubElement(
        dokument,
        "FormCode",
        {"systemCode": metadane.kod_systemowy, "schemaVersion": metadane.wersja_schemy},
    )
    form_code.text = metadane.treść_form_code
    ET.SubElement(dokument, "FileName").text = metadane.nazwa_pliku
    ET.SubElement(dokument, "ContentLength").text = str(
        metadane.rozmiar_xml
    )
    hash_dokumentu = ET.SubElement(
        dokument,
        "HashValue",
        {"algorithm": "SHA-256", "encoding": "Base64"},
    )
    hash_dokumentu.text = metadane.hash_sha256

    podpisy = ET.SubElement(
        dokument,
        "FileSignatureList",
        {"filesNumber": str(len(czesci))},
    )
    opakowanie = ET.SubElement(podpisy, "Packaging")
    ET.SubElement(
        opakowanie,
        "SplitZip",
        {"type": "split", "mode": "zip"},
    )
    szyfrowanie_el = ET.SubElement(podpisy, "Encryption")
    aes = ET.SubElement(
        szyfrowanie_el,
        "AES",
        {"size": "256", "block": "16", "mode": "CBC", "padding": "PKCS#7"},
    )
    # IV leży WEWNĄTRZ elementu AES (przykład MF), nie obok Encryption.
    iv_el = ET.SubElement(
        aes, "IV", {"bytes": "16", "encoding": "Base64"}
    )
    iv_el.text = iv_b64

    for numer, (nazwa, rozmiar, md5) in enumerate(czesci, start=1):
        podpis = ET.SubElement(podpisy, "FileSignature")
        ET.SubElement(podpis, "OrdinalNumber").text = str(numer)
        ET.SubElement(podpis, "FileName").text = nazwa
        ET.SubElement(podpis, "ContentLength").text = str(rozmiar)
        hash_czesci = ET.SubElement(
            podpis,
            "HashValue",
            {"algorithm": "MD5", "encoding": "Base64"},
        )
        hash_czesci.text = md5

    if auth_data_b64 is not None:
        ET.SubElement(root, "AuthData").text = auth_data_b64

    return _dokument(root)


def init_upload_z_paczki(
    xml: bytes,
    paczka: szyfrowanie.PaczkaZaszyfrowana,
    dane_autoryzujace: DaneAutoryzujace,
) -> bytes:
    """Kompletne metadane InitUpload dla zaszyfrowanej paczki.

    Dokument DaneAutoryzujace jest szyfrowany TUTAJ tym samym kluczem AES
    i tym samym IV co część JPK — wspólnota klucza jest wymogiem
    dokumentacji schemy InitUpload (element ``AuthData``), a nie
    wyborem programu."""
    treść, system, wersja = kod_formularza(xml)
    auth_zaszyfrowane = szyfrowanie.aes_szyfruj(
        dane_autoryzujace.xml(), paczka.klucz_aes, paczka.iv
    )
    metadane = MetadaneDokumentu(
        treść_form_code=treść,
        kod_systemowy=system,
        wersja_schemy=wersja,
        nazwa_pliku=paczka.nazwa_wpisu,
        rozmiar_xml=len(xml),
        hash_sha256=szyfrowanie.sha256_b64(xml),
    )
    return init_upload_xml(
        metadane=metadane,
        klucz_aes_zaszyfrowany_b64=base64.b64encode(
            paczka.klucz_aes_zaszyfrowany
        ).decode("ascii"),
        iv_b64=base64.b64encode(paczka.iv).decode("ascii"),
        czesci=[
            (
                szyfrowanie.nazwa_czesci(paczka.nazwa_wpisu, 1),
                len(paczka.zaszyfrowane),
                szyfrowanie.md5_b64(paczka.zaszyfrowane),
            )
        ],
        auth_data_b64=base64.b64encode(auth_zaszyfrowane).decode("ascii"),
    )

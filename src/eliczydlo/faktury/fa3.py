"""Generator XML FA(3) z `DaneFaktury`.

Budowany drzewem `lxml.etree` (nie string-formatowaniem jak w
`scripts/_fa3_szablon_seed.xml` narzędzia `scripts/ksef_testdata.py` — tam
syntetyczne i stałe; tu dane pochodzą od kontrahenta, więc nazwy/adresy
muszą przejść przez prawidłowe escapowanie XML, nie interpolację
łańcuchów).

Kolejność i nazwy elementów zweryfikowane wprost ze schemą
(`eliczydlo/core/schematy_xsd/schemat_FA(3)_v1-0E.xsd`) — sekcje: Podmiot2/JST/GV
(zawsze wymagane, bez domyślnej wartości: "1"=Tak z Podmiot3, "2"=Nie), grupy P_13_x/P_14_x per stawka VAT (opcjonalne
sekwencje, emitowane tylko dla stawek faktycznie użytych), Zwolnienie
(xsd:choice: P_19+P_19A gdy zwolniony_113, P_19N gdy nie), Adnotacje
(P_16..P_23, PMarzy — wszystkie "Nie" dla zwykłej krajowej sprzedaży
B2B/B2G), RodzajFaktury="VAT" (faktura podstawowa)
albo "KOR" (faktura korygująca, `DaneFaktury.korekta` — opis wyboru
struktury wierszy przy `_korekta` niżej) albo "ZAL" (faktura zaliczkowa,
`DaneFaktury.zaliczka`)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import Decimal

from lxml import etree

from eliczydlo.bledy import FakturyError
from eliczydlo.faktury.model import (
    _GRUPA_STAWKI,
    PODSTAWA_ZWOLNIENIA_SME,
    PODSTAWA_ZWOLNIENIA_UST_1,
    PODSTAWA_ZWOLNIENIA_UST_9,
    DaneFaktury,
    Podmiot,
    PodmiotTrzeci,
    PozycjaFaktury,
    podsumuj_pozycje,
    prefiks_vat_ue,
)
from eliczydlo.oss.model import RODZAJE_PROGOWE, STAWKA_VAT_POZA_KRAJEM

_NS_MAIN = "http://crd.gov.pl/wzor/2025/06/25/13775/"
_NS_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/"
_NS_XSI = "http://www.w3.org/2001/XMLSchema-instance"


def _el(parent: etree._Element, tag: str, text: object = None, **attrib: str) -> etree._Element:
    e = etree.SubElement(parent, tag, **attrib)
    if text is not None:
        e.text = str(text)
    return e


def _dane_identyfikacyjne_nabywcy(dane_id: etree._Element, nabywca: Podmiot) -> None:
    """Wybór identyfikatora nabywcy w `TPodmiot2` (xsd:choice): NIP krajowy,
    `KodUE` + `NrVatUE` dla nabywcy z UE (WDT, np I), `KodKraju` + `NrID` dla
    nabywcy spoza UE (eksport). Napis `nip` niesie wtedy odpowiedni numer bez
    prefiksu kraju, a prefiks dokłada się tutaj."""
    if nabywca.rodzaj_id == "nip":
        _el(dane_id, "NIP", nabywca.nip)
    elif nabywca.rodzaj_id == "brak_id":
        _el(dane_id, "BrakID", "1")
    elif nabywca.rodzaj_id == "vat_ue":
        _el(dane_id, "KodUE", prefiks_vat_ue(nabywca.kod_kraju))
        _el(dane_id, "NrVatUE", nabywca.nip)
    else:
        _el(dane_id, "KodKraju", nabywca.kod_kraju)
        _el(dane_id, "NrID", nabywca.nip)


def _kod_stawki_linii(stawka: str) -> str:
    """P_12 (stawka na wierszu) używa "0 KR" dla 0% krajowego —
    TStawkaPodatku nie dopuszcza gołego "0"."""
    return "0 KR" if stawka == "0" else stawka


def _w_procedurze_unijnej(pozycja: PozycjaFaktury) -> bool:
    """Sprzedaż OSS w kraju konsumenta (dział XII rozdział 6a ustawy o VAT): pola P_12_XII, P_13_5 i P_14_5.
    Import IOSS to inny rozdział (9), dla którego schemat osobnych pól nie ma."""
    return (
        pozycja.oss is not None and pozycja.oss.stawka_panstwa is not None and pozycja.oss.rodzaj in RODZAJE_PROGOWE
    )


def _numer_rachunku_do_xml(iban: str) -> str:
    """`TNrRB` (schema `Fa/Platnosc/RachunekBankowy/NrRB`) nie narzuca
    formatu poza długością (10-34 znaki) — ale `rachunek_bankowy.iban`
    (migracja 0026) trzyma numer W POSTACI, W JAKIEJ PODAŁ GO CZŁOWIEK,
    czyli czasem ze spacjami/myślnikami (ta sama zasada co
    `weryfikacja_rachunku.rachunek`, migracja 0018). KSeF ma dostać
    czysty numer, nie jego wizualne formatowanie z kartoteki.

    CELOWO różni się od `rachunek_bankowy.iban_znormalizowany`
    (kolumna generowana w migracji 0026): tamta dodatkowo ZDEJMUJE
    prefiks kraju „PL", bo służy do porównań rachunku krajowego
    zapisanego z prefiksem i bez niego. Tu chodzi o PEŁNY, prawdziwy
    numer do wysłania — zdjęcie prefiksu kraju byłoby błędem, nie
    normalizacją.

    Funkcja jest idempotentna (wywołanie na już znormalizowanym numerze
    nic nie zmienia) — warunek, od którego zależy round-trip
    `faktury.odtworz.sprawdz_odtworzenie`: `dane.rachunek_iban`
    odtworzony z bazy (`faktura_sprzedazy.rachunek_bankowy_iban`, ten
    sam surowy zapis co przy pierwszym wystawieniu) i przepuszczony
    przez tę funkcję drugi raz musi dać BAJT W BAJT to samo, co dała
    pierwsza budowa XML."""
    return "".join(znak for znak in iban if not znak.isspace()).replace("-", "").upper()


#: `TypKorekty`-owy rodzaj korygowanej faktury → `RodzajFaktury` w FA(3).
_RODZAJ_KOREKTY: dict[str, str] = {"VAT": "KOR", "ZAL": "KOR_ZAL", "ROZ": "KOR_ROZ"}


def _korekta(fa: etree._Element, dane: DaneFaktury) -> None:
    """Sekwencja korekty w `Fa`, zaraz po `RodzajFaktury` — kolejność
    wprost z `xsd:sequence` elementu `Fa` w `schemat_FA(3)_v1-0E.xsd`:
    `RodzajFaktury`, potem opcjonalna sekwencja `PrzyczynaKorekty`,
    `TypKorekty`, `DaneFaKorygowanej` (1..50000), `OkresFaKorygowanej`,
    `NrFaKorygowany`, `Podmiot1K`, `Podmiot2K`, `P_15ZK`. Program używa
    trzech pierwszych: `OkresFaKorygowanej` dotyczy opustu za okres (art.
    106j ust. 3), `NrFaKorygowany` — błędnego numeru, `Podmiot1K`/
    `Podmiot2K` — błędnych danych stron, `P_15ZK` — faktury zaliczkowej.

    `DaneFaKorygowanej`: `DataWystFaKorygowanej`, `NrFaKorygowanej`, potem
    `xsd:choice` — `NrKSeF`=1 z `NrKSeFFaKorygowanej` (faktura korygowana
    jest w KSeF) albo `NrKSeFN`=1 (wystawiona poza KSeF). Program koryguje
    wyłącznie faktury przyjęte w KSeF (`uslugi.faktury.koryguj_i_zaksieguj`
    odmawia innym), więc zawsze pierwsza gałąź.

    STRUKTURA WIERSZY (`FaWiersz`) — metoda „przed i po" (broszura MF o
    FA(3); wiążąca jest tu dokumentacja schemy cytowana niżej): korygowana pozycja występuje DWA
    razy, jako osobne wiersze z odrębną numeracją `NrWierszaFa` — najpierw
    stan przed korektą ze znacznikiem `StanPrzed`=1, potem stan po korekcie
    bez znacznika. To jest dokładnie przypadek z dokumentacji elementu
    `FaWiersz/StanPrzed` w schemie („korekta dotyczy danych wykazanych w
    pozycjach faktury i jest dokonywana w sposób polegający na wykazaniu
    danych przed korektą i po korekcie jako osobnych wierszy z odrębną
    numeracją"). Wybrana zamiast jednego wiersza z różnicą w P_11, bo
    wiersz różnicy wymaga ujemnych albo „ułamkowych"
    ilości i cen, których nabywca nie odczyta, a wiersze przed/po pokazują
    wprost, co się zmieniło. Kwoty w nagłówku (`P_13_x`, `P_14_x`, `P_15`)
    to RÓŻNICE — dokumentacja `P_13_1` w schemie: „W przypadku faktur
    korygujących — kwota różnicy, o której mowa w art. 106j ust. 2 pkt 5
    ustawy", `P_15`: „korekta kwoty wynikającej z faktury korygowanej".
    Liczy je `DaneFaktury.sumy_per_stawka` — wiersz `stan_przed` wchodzi
    do sum ze znakiem minus (`faktury.model.podsumuj_pozycje`).

    `TP` (`Fa/TP`, opcjonalny) NIE jest emitowany — tak samo jak w fakturze
    podstawowej: znacznik powiązań TP program trzyma w rejestrze VAT i JPK
    (`rejestr_vat_sprzedaz.tp`), nie w XML faktury. Korekta
    przejmuje go z wiersza rejestru faktury korygowanej."""
    korekta = dane.korekta
    assert korekta is not None
    _el(fa, "PrzyczynaKorekty", korekta.przyczyna)
    _el(fa, "TypKorekty", str(korekta.typ))
    dane_kor = etree.SubElement(fa, "DaneFaKorygowanej")
    _el(dane_kor, "DataWystFaKorygowanej", korekta.data_wystawienia_korygowanej.isoformat())
    _el(dane_kor, "NrFaKorygowanej", korekta.numer_korygowanej)
    _el(dane_kor, "NrKSeF", "1")
    _el(dane_kor, "NrKSeFFaKorygowanej", korekta.nr_ksef_korygowanej)
    # `P_15ZK` stoi w sekwencji KOR za `DaneFaKorygowanej` (XSD, grupa z `P_15ZK`),
    # przed `FakturaZaliczkowa`. Tylko KOR_ZAL i KOR_ROZ; dla KOR (FV) brak elementu.
    kwota_przed = dane.kwota_przed_korekty
    if kwota_przed is not None:
        _el(fa, "P_15ZK", str(kwota_przed))


def _znacznik_xml(wartosc: bool | None, nazwa: str, opis: str) -> str:
    """Znacznik FA(3) `JST` albo `GV` (xsd:integer: 1 = Tak, 2 = Nie). `None` to brak odpowiedzi: dokumentu
    wtedy się nie buduje, bo program nie zgaduje (reguła 5 AGENTS.md)."""
    if wartosc is None:
        raise FakturyError(
            f"Faktura nie ma odpowiedzi na znacznik {nazwa}: wskaż, czy dotyczy {opis}, „tak” albo „nie”. "
            "Program tego nie zgaduje.",
            kod="faktury.znacznik_podmiotu_brak",
        )
    return "1" if wartosc else "2"


def _podmiot3(root: etree._Element, podmiot: PodmiotTrzeci) -> None:
    """Podmiot3 (FA(3), do 100 sztuk) między `Podmiot2` a `Fa`. W `TPodmiot3` najpierw `DaneIdentyfikacyjne`
    (NIP, potem `Nazwa`), potem `Rola`. Adresu i danych kontaktowych program nie wpisuje."""
    podmiot3 = etree.SubElement(root, "Podmiot3")
    dane_id = etree.SubElement(podmiot3, "DaneIdentyfikacyjne")
    _el(dane_id, "NIP", podmiot.nip)
    _el(dane_id, "Nazwa", podmiot.nazwa)
    _el(podmiot3, "Rola", str(podmiot.rola))


def buduj_fa3(dane: DaneFaktury, data_wytworzenia: datetime | date | None = None) -> bytes:
    """Zwraca gotowe do walidacji/wysyłki bajty XML (UTF-8, z deklaracją).

    `DataWytworzeniaFa` ma literę Z, więc jest w UTC. Czas bez strefy traktujemy jak UTC, czas ze strefą
    przeliczamy na UTC, a domyślny czas to bieżący UTC. `datetime.now()` dawało czas lokalny z literą Z,
    czyli fakturę przesuniętą o godzinę zimą i o dwie latem. Sama data (`date`) to początek tego dnia w UTC,
    tak jak wcześniej, gdy funkcja przyjmowała dowolny obiekt z `strftime`.
    """
    if data_wytworzenia is None:
        wytworzenie = datetime.now(UTC)
    elif not isinstance(data_wytworzenia, datetime):
        wytworzenie = datetime.combine(data_wytworzenia, time(), tzinfo=UTC)
    elif data_wytworzenia.tzinfo is None:
        wytworzenie = data_wytworzenia
    else:
        wytworzenie = data_wytworzenia.astimezone(UTC)

    nsmap = {None: _NS_MAIN, "etd": _NS_ETD, "xsi": _NS_XSI}
    root = etree.Element("Faktura", nsmap=nsmap)

    naglowek = etree.SubElement(root, "Naglowek")
    _el(naglowek, "KodFormularza", "FA", kodSystemowy="FA (3)", wersjaSchemy="1-0E")
    _el(naglowek, "WariantFormularza", "3")
    _el(naglowek, "DataWytworzeniaFa", wytworzenie.strftime("%Y-%m-%dT%H:%M:%SZ"))
    _el(naglowek, "SystemInfo", "Eliczydlo")

    podmiot1 = etree.SubElement(root, "Podmiot1")
    # NIP sprzedawcy z kodem PL przy WDT i np II (art. 97 ust. 10 pkt 2 i 3) oraz przy pośredniku.
    if dane.wymaga_prefiksu_pl:
        _el(podmiot1, "PrefiksPodatnika", "PL")
    dane_id1 = etree.SubElement(podmiot1, "DaneIdentyfikacyjne")
    _el(dane_id1, "NIP", dane.sprzedawca.nip)
    _el(dane_id1, "Nazwa", dane.sprzedawca.nazwa)
    adres1 = etree.SubElement(podmiot1, "Adres")
    _el(adres1, "KodKraju", dane.sprzedawca.kod_kraju)
    _el(adres1, "AdresL1", dane.sprzedawca.adres_l1)
    _el(adres1, "AdresL2", dane.sprzedawca.adres_l2)

    podmiot2 = etree.SubElement(root, "Podmiot2")
    dane_id2 = etree.SubElement(podmiot2, "DaneIdentyfikacyjne")
    _dane_identyfikacyjne_nabywcy(dane_id2, dane.nabywca)
    _el(dane_id2, "Nazwa", dane.nabywca.nazwa)
    adres2 = etree.SubElement(podmiot2, "Adres")
    _el(adres2, "KodKraju", dane.nabywca.kod_kraju)
    _el(adres2, "AdresL1", dane.nabywca.adres_l1)
    _el(adres2, "AdresL2", dane.nabywca.adres_l2)
    _el(podmiot2, "JST", _znacznik_xml(dane.jst, "JST", "jednostki podrzędnej JST"))
    _el(podmiot2, "GV", _znacznik_xml(dane.gv, "GV", "członka grupy VAT"))
    for podmiot3 in dane.podmiot3:
        _podmiot3(root, podmiot3)

    fa = etree.SubElement(root, "Fa")
    _el(fa, "KodWaluty", dane.waluta)
    _el(fa, "P_1", dane.data_wystawienia.isoformat())
    _el(fa, "P_1M", dane.miejsce_wystawienia)
    _el(fa, "P_2", dane.numer)
    if dane.okres_od is not None and dane.okres_do is not None:
        # Okres rozliczeniowy (art. 106i ust. 8) podany przez wystawiającego, bez wyprowadzania z daty sprzedaży.
        # Zastępuje `P_6`: schemat FA(3) nie łączy `OkresFa/P_6_Od` z `P_6`, więc P_6 nie idzie.
        okres = etree.SubElement(fa, "OkresFa")
        _el(okres, "P_6_Od", dane.okres_od.isoformat())
        _el(okres, "P_6_Do", dane.okres_do.isoformat())
    elif dane.data_sprzedazy != dane.data_wystawienia:
        _el(fa, "P_6", dane.data_sprzedazy.isoformat())

    # Grupy P_13_x/P_14_x to w schemie FA(3) `xsd:sequence` o STAŁEJ
    # kolejności (P_13_1 23%, P_13_2 8%, P_13_3 5%, ..., P_13_6_1 0%,
    # P_13_7 zw), więc idą w kolejności `_GRUPA_STAWKI`, nie w kolejności
    # napisów stawek — `sorted` dawał "0" przed "23" i "5" przed "8",
    # czyli XML niezgodny z XSD dla faktury wielostawkowej.
    sumy = dane.sumy_per_stawka()
    unijne = [p for p in dane.pozycje if _w_procedurze_unijnej(p)]
    unijne_netto = sum((p.wartosc_netto for p in unijne), Decimal("0.00"))
    for stawka, (grupa, ma_p14) in _GRUPA_STAWKI.items():
        if unijne and grupa == "6_1":
            # Sprzedaż w procedurze OSS ma własne pola przed grupą 0 % i nie wchodzi do P_13_8.
            _el(fa, "P_13_5", str(unijne_netto))
            _el(fa, "P_14_5", str(sum((p.vat_panstwa for p in unijne), Decimal("0.00"))))
        if stawka not in sumy:
            continue
        netto, vat = sumy[stawka]
        if stawka == STAWKA_VAT_POZA_KRAJEM and unijne:
            if all(_w_procedurze_unijnej(p) for p in dane.pozycje if p.stawka_vat == stawka):
                continue
            netto -= unijne_netto
        _el(fa, f"P_13_{grupa}", str(netto))
        if ma_p14:
            _el(fa, f"P_14_{grupa}", str(vat))

    _el(fa, "P_15", str(dane.brutto))

    adnotacje = etree.SubElement(fa, "Adnotacje")
    # Metoda kasowa (art. 106e ust. 1 pkt 16): "1" tylko dla faktury, w której obowiązek powstaje z zapłat.
    _el(adnotacje, "P_16", "1" if dane.metoda_kasowa else "2")
    _el(adnotacje, "P_17", "2")  # samofakturowanie: nie
    # Odwrotne obciążenie (XSD: "1" gdy nabywca rozlicza podatek): np II zawsze (art. 100 ust. 1 pkt 4),
    # np I według wskazania nabywcy.
    _el(adnotacje, "P_18", "1" if dane.czy_odwrotne_obciazenie else "2")
    # Obowiązkowy MPP (zadanie, art. 106e ust. 1 pkt 18a
    # ustawy o VAT): "1" gdy jakakolwiek pozycja jest z załącznika nr 15
    # ORAZ wartość brutto CAŁEJ faktury przekracza próg — patrz
    # DaneFaktury.czy_mpp_obowiazkowy (próg MPP z rejestru reguł).
    _el(adnotacje, "P_18A", "1" if dane.czy_mpp_obowiazkowy else "2")

    zwolnienie = etree.SubElement(adnotacje, "Zwolnienie")
    if dane.tryb_vat == "zwolniony_113":
        _el(zwolnienie, "P_19", "1")
        if dane.zwolnienie_sme_kraj is not None:
            # Zwolnienie w innym państwie wynika z jego prawa i tego, że podatnik ma numer EX,
            # więc to „inna podstawa prawna” (P_19C), a nie przepis ustawy o VAT z P_19A.
            if dane.zwolnienie_sme_ex is None:
                raise ValueError("Zwolnienie SME wymaga numeru EX z profilu SME.")
            _el(
                zwolnienie,
                "P_19C",
                f"{PODSTAWA_ZWOLNIENIA_SME}, numer EX {dane.zwolnienie_sme_ex}, "
                f"państwo {dane.zwolnienie_sme_kraj}",
            )
        else:
            podstawa = PODSTAWA_ZWOLNIENIA_UST_9 if dane.zwolnienie_ust_9 else PODSTAWA_ZWOLNIENIA_UST_1
            _el(zwolnienie, "P_19A", podstawa)
    else:
        _el(zwolnienie, "P_19N", "1")

    nowe_srodki = etree.SubElement(adnotacje, "NoweSrodkiTransportu")
    _el(nowe_srodki, "P_22N", "1")  # brak dostawy nowych środków transportu
    # Procedura trójstronna uproszczona, drugi w kolejności podatnik (XSD: "1" z adnotacją art. 136 ust. 1 pkt 1).
    _el(adnotacje, "P_23", "1" if dane.vat_ue_posrednik else "2")
    pmarzy = etree.SubElement(adnotacje, "PMarzy")
    _el(pmarzy, "P_PMarzyN", "1")  # procedura marży: nie

    if dane.korekta is not None:
        # Faktura korygująca: KOR, KOR_ZAL (korekta zaliczki) albo KOR_ROZ (korekta rozliczenia).
        _el(fa, "RodzajFaktury", _RODZAJ_KOREKTY[dane.korekta.rodzaj_korygowanej])
        _korekta(fa, dane)
        if dane.rozliczone_zaliczki:
            # KOR_ROZ: zaliczki zostają te same, `FakturaZaliczkowa` za `P_15ZK`, przed `FaWiersz`.
            _faktura_zaliczkowa(fa, dane)
    elif dane.zaliczka is not None:
        # Faktura zaliczkowa (art. 106b ust. 1 pkt 4 ustawy o VAT): P_13_x i P_14_x
        # to kwoty zaliczki, P_15 to zapłacona kwota, pozycje to zamówienie.
        _el(fa, "RodzajFaktury", "ZAL")
    elif dane.rozliczone_zaliczki:
        # Faktura rozliczeniowa (art. 106f ust. 3): sumy pomniejszone o zaliczki,
        # numery zaliczek w `FakturaZaliczkowa` przed `FaWiersz`.
        _el(fa, "RodzajFaktury", "ROZ")
        _faktura_zaliczkowa(fa, dane)
    else:
        _el(fa, "RodzajFaktury", "VAT")  # faktura podstawowa
    # Adnotacje pośrednika (art. 136 ust. 1 pkt 1, 2 i 4) jako pary klucz-wartość `DodatkowyOpis`:
    # FA(3) nie ma dla nich osobnych pól.
    for klucz, wartosc in dane.adnotacje_posrednika:
        opis = etree.SubElement(fa, "DodatkowyOpis")
        _el(opis, "Klucz", klucz)
        _el(opis, "Wartosc", wartosc)

    # Faktura zaliczkowa nie ma `FaWiersz`: jej pozycje to zamówienie w `Zamowienie`
    # (art. 106f ust. 1 pkt 4), dopisane na końcu, za `Platnosc`.
    pozycje_faktury = () if dane.zaliczka is not None else dane.pozycje
    for lp, pozycja in enumerate(pozycje_faktury, start=1):
        wiersz = etree.SubElement(fa, "FaWiersz")
        _el(wiersz, "NrWierszaFa", str(lp))
        _el(wiersz, "P_7", pozycja.nazwa)
        _el(wiersz, "P_8A", pozycja.jm)
        _el(wiersz, "P_8B", str(pozycja.ilosc))
        _el(wiersz, "P_9A", str(pozycja.cena_netto))
        _el(wiersz, "P_11", str(pozycja.wartosc_netto))
        # Kwota podatku pozycji (`P_11Vat`) tylko przy stawkach z podatkiem, tak jak `P_14` w grupach.
        if _GRUPA_STAWKI[pozycja.stawka_vat][1]:
            _el(wiersz, "P_11Vat", str(pozycja.kwota_vat(dane.data_sprzedazy)))
        _el(wiersz, "P_12", _kod_stawki_linii(pozycja.stawka_vat))
        if _w_procedurze_unijnej(pozycja) and pozycja.oss is not None:
            _el(wiersz, "P_12_XII", str(pozycja.oss.stawka_panstwa))
        # `KursWaluty` na wierszu (sekwencja `FaWiersz`: po `Procedura`, przed
        # `StanPrzed`) — kurs, po którym liczy się podstawa w złotych
        # (dział VI ustawy o VAT). Faktura w PLN nie ma go wcale.
        if dane.kurs is not None:
            _el(wiersz, "KursWaluty", str(dane.kurs.kurs))
        if pozycja.stan_przed:
            # Ostatni element sekwencji `FaWiersz` w schemie (po `P_12`,
            # `P_12_XII`, `P_12_Zal_15`, `KwotaAkcyzy`, `GTU`, `Procedura`,
            # `KursWaluty` — wszystkie pomijane w tym generatorze).
            _el(wiersz, "StanPrzed", "1")

    # `Platnosc` (opcjonalny, kolejność zweryfikowana wprost w schemie:
    # `Fa/Platnosc` jest umieszczony PO `Fa/FaWiersz` i `Fa/Rozliczenie`,
    # oba pomijane w tym generatorze — dopisanie `Platnosc` jako ostatni
    # emitowany element `Fa` jest więc zgodne z `xsd:sequence`, bez
    # ryzyka złamania kolejności).: kreator zbiera
    # termin płatności, `None` (domyślne, dotychczasowe wywołania) nie
    # dodaje niczego — XML bez zmian dla wszystkich wywołań sprzed.
    #
    # `RachunekBankowy` — DRUGI, NIEZALEŻNY powód, żeby
    # `Platnosc` w ogóle powstał: `Platnosc/RachunekBankowy` istnieje w
    # schemie od zawsze (`minOccurs="0" maxOccurs="100"`, zweryfikowane
    # wprost w XSD — żadna dotąd wysłana faktura nie jest przez to
    # niewalidująca), ale generator go nie emitował, więc nabywca
    # pobierający fakturę Z KSeF (główna droga od 2026 r.) nie widział
    # rachunku, który widnieje na PDF-ie. Wewnątrz
    # `Platnosc` schema wymaga KOLEJNOŚCI `TerminPlatnosci` PRZED
    # `RachunekBankowy` — stąd `if` niżej jest w tej samej kolejności.
    #
    # `dane.rachunek_iban is None` NIGDY nie dostaje wartości zastępczej
    # (dzisiejszego rachunku domyślnego) — to jest NULL faktury sprzed
    # migracji 0027 (`faktury.odtworz.odtworz_z_bazy` przenosi go
    # wiernie) albo faktury zbudowanej bez przejścia przez
    # `faktury.wystaw.wystaw` (np. część testów `test_faktury_fa3.py`
    # sprzed zadania /) — w obu przypadkach sekcja ma być
    # POMINIĘTA, nie wymyślona (ten sam powód co pusta linijka na PDF-ie,
    # patrz `faktury.wizualizacja.generuj_pdf`).
    if dane.termin_platnosci is not None or dane.rachunek_iban is not None:
        platnosc = etree.SubElement(fa, "Platnosc")
        if dane.termin_platnosci is not None:
            termin_platnosci = etree.SubElement(platnosc, "TerminPlatnosci")
            _el(termin_platnosci, "Termin", dane.termin_platnosci.isoformat())
        if dane.rachunek_iban is not None:
            rachunek_bankowy = etree.SubElement(platnosc, "RachunekBankowy")
            _el(rachunek_bankowy, "NrRB", _numer_rachunku_do_xml(dane.rachunek_iban))
            if dane.rachunek_bank:
                _el(rachunek_bankowy, "NazwaBanku", dane.rachunek_bank)

    if dane.zaliczka is not None:
        _zamowienie(fa, dane)

    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def _faktura_zaliczkowa(fa: etree._Element, dane: DaneFaktury) -> None:
    """Numery faktur zaliczkowych rozliczanych fakturą ROZ (art. 106f ust. 3 i 4
    ustawy o VAT). Zaliczka w KSeF jest wskazana numerem KSeF; poza KSeF
    znacznikiem `NrKSeFZN` i numerem faktury. `FakturaZaliczkowa` stoi w
    `xsd:sequence` elementu `Fa` przed `FaWiersz`."""
    for rozliczana in dane.rozliczone_zaliczki:
        fz = etree.SubElement(fa, "FakturaZaliczkowa")
        if rozliczana.nr_ksef is not None:
            _el(fz, "NrKSeFFaZaliczkowej", rozliczana.nr_ksef)
        else:
            _el(fz, "NrKSeFZN", "1")
            _el(fz, "NrFaZaliczkowej", rozliczana.numer)


def _zamowienie(fa: etree._Element, dane: DaneFaktury) -> None:
    """Zamówienie faktury zaliczkowej (`Fa/Zamowienie`, art. 106f ust. 1 pkt 4).
    `WartoscZamowienia` to wartość z uwzględnieniem kwoty podatku, a każdy wiersz
    podaje netto i podatek osobno. Kolejność elementów wg `xsd:sequence` w schemie."""
    zamowienie = etree.SubElement(fa, "Zamowienie")
    # Wiersze `stan_przed` (korekta ZAL) nie wchodzą do wartości zamówienia po korekcie.
    po_korekcie = tuple(p for p in dane.pozycje if not p.stan_przed)
    sumy_zamowienia = podsumuj_pozycje(
        po_korekcie, dane.data_sprzedazy, nabywca_podatnik=dane.nabywca.czy_podatnik
    )
    _el(zamowienie, "WartoscZamowienia", str(sumy_zamowienia.brutto))
    for lp, pozycja in enumerate(dane.pozycje, start=1):
        wiersz = etree.SubElement(zamowienie, "ZamowienieWiersz")
        _el(wiersz, "NrWierszaZam", str(lp))
        _el(wiersz, "P_7Z", pozycja.nazwa)
        _el(wiersz, "P_8AZ", pozycja.jm)
        _el(wiersz, "P_8BZ", str(pozycja.ilosc))
        _el(wiersz, "P_9AZ", str(pozycja.cena_netto))
        _el(wiersz, "P_11NettoZ", str(pozycja.wartosc_netto))
        _el(wiersz, "P_11VatZ", str(pozycja.kwota_vat(dane.data_sprzedazy)))
        _el(wiersz, "P_12Z", _kod_stawki_linii(pozycja.stawka_vat))
        if pozycja.stan_przed:
            # Ostatni element `ZamowienieWiersz` w schemie (po `P_12Z`), jak `StanPrzed` w `FaWiersz`.
            _el(wiersz, "StanPrzedZ", "1")

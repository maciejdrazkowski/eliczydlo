"""A-4: wynik dosyłki niesie `storno_nieudane` (faktura odrzucona przez KSeF, której ujęcia nie dało się zdjąć).
Pole musi być widoczne z numerem faktury i powodem. Strona czyta je z JSON-owego wyniku zadania (`podsumuj`).
Okno (`gui/screens/faktury_sprzedaz.py`) i CLI (`__main__.py`) biorą to samo pole z `WynikDosylkiFaktury`.
"""

from eliczydlo.web.podsumowania_zadan import podsumuj

_POWOD = "dekret 17 jest już rozliczony; zdejmij rozliczenie w księgach"


def test_storno_nieudane_pokazuje_numer_i_powod_na_stronie():
    wynik = {
        "wynik": [
            {
                "dosylka": {
                    "faktura_id": 3,
                    "numer": "FV/2026/3",
                    "nr_ksef": None,
                    "status": "odrzucona",
                    "powod_odrzucenia": "Duplikat",
                    "powod_pominiecia": None,
                    "storno_nieudane": _POWOD,
                    "ostrzezenia_bezpieczenstwa": [],
                }
            },
        ]
    }

    assert podsumuj("ksef_dosylka", wynik) == [
        "Faktura FV/2026/3: odrzucona przez KSeF: Duplikat",
        f"Faktura FV/2026/3: NIE UDAŁO SIĘ zdjąć ujęcia: {_POWOD}",
    ]


def test_bez_storna_nieudanego_strona_nie_dopisuje_linii():
    """Storno udane (`storno_nieudane` puste): odrzucona faktura ma jedną linię, jak dotąd."""
    wynik = {
        "wynik": [
            {
                "dosylka": {
                    "faktura_id": 4,
                    "numer": "FV/2026/4",
                    "nr_ksef": None,
                    "status": "odrzucona",
                    "powod_odrzucenia": "Duplikat",
                    "powod_pominiecia": None,
                    "storno_nieudane": None,
                    "ostrzezenia_bezpieczenstwa": [],
                }
            },
        ]
    }

    assert podsumuj("ksef_dosylka", wynik) == ["Faktura FV/2026/4: odrzucona przez KSeF: Duplikat"]

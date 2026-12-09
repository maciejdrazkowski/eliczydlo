"""Kanał strony: `podsumuj` układa wynik zadania `faktura_wystaw` w linie
z TYCH SAMYCH pól co okno, więc `WynikWystawienia.ostrzezenia_limitu_vat`
nie ginie między kolejką a ekranem podsumowania zadania."""

from eliczydlo.web.podsumowania_zadan import podsumuj


def test_podsumowanie_zadania_pokazuje_ostrzezenie_limitu_vat():
    linie = podsumuj(
        "faktura_wystaw",
        {
            "wynik": {
                "wystawienie": {
                    "numer": "FV/2026/2",
                    "status": "offline",
                    "nr_ksef": None,
                    "ostrzezenia_limitu_vat": [
                        "Ta sprzedaż przekroczyła limit zwolnienia z VAT: suma "
                        "narastająco po niej 241000,00 z 240000,00 zł."
                    ],
                },
            },
        },
    )

    oczekiwane = (
        "Limit zwolnienia z VAT: Ta sprzedaż przekroczyła limit zwolnienia z VAT: "
        "suma narastająco po niej 241000,00 z 240000,00 zł."
    )
    assert oczekiwane in linie


def test_podsumowanie_bez_ostrzezenia_limitu_nie_dodaje_pustej_linii():
    linie = podsumuj(
        "faktura_wystaw",
        {
            "wynik": {
                "wystawienie": {
                    "numer": "FV/2026/2",
                    "status": "offline",
                    "nr_ksef": None,
                    "ostrzezenia_limitu_vat": [],
                },
            },
        },
    )

    assert not [linia for linia in linie if linia.startswith("Limit zwolnienia z VAT:")]

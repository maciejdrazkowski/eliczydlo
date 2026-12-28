"""`ui.js` wymienia nazwę kontrahenta z kartoteki, gdy zmieni się identyfikator nabywcy.

Nazwa wstawiona przez serwer nie ma `data-wpisana-przez-skrypt`. Przy starcie skrypt zapamiętuje ją jako wpisaną
przez siebie, gdy stoi dokładnie przy kontrahencie z listy, więc zmiana NIP-u na innego kontrahenta ją wymienia.
Nazwa wpisana ręcznie, która nie jest nazwą z listy, zostaje po zmianie NIP-u.
Prawdziwy plik biegnie w Node z atrapą dokumentu, tak jak w `test_ui_js_przy_rodzaju.py`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import eliczydlo.web

_UI_JS = Path(eliczydlo.web.__file__).parent / "static" / "ui.js"
_SKRYPT = r"""
const fs=require("fs"),vm=require("vm");
function el(){return{attrs:{},value:"",list:null,classList:{contains(){return false},add(){},remove(){},toggle(){}},setAttribute(k,v){this.attrs[k]=v},getAttribute(k){return k in this.attrs?this.attrs[k]:null},hasAttribute(k){return k in this.attrs},querySelector(){return null},querySelectorAll(){return []},matches(){return false},parentNode:{},nextElementSibling:null}}
// Nowy dokument dla każdego przebiegu: NIP z listą A i B, nazwa startowa, potem zmiana NIP-u na B.
function przebieg(nazwaStartowa) {
  const zd={};
  const nip=el(); nip.attrs["data-wypelnij"]="nabywca_nazwa"; nip.value="1111111111";
  const nazwa=el(); nazwa.value=nazwaStartowa;
  const opcjaA=el(); opcjaA.value="1111111111"; opcjaA.attrs["data-nazwa"]="Firma A";
  const opcjaB=el(); opcjaB.value="2222222222"; opcjaB.attrs["data-nazwa"]="Firma B";
  nip.list={options:[opcjaA,opcjaB]};
  const doc={addEventListener(n,f){(zd[n]=zd[n]||[]).push(f)},createElement:el,
    querySelectorAll:(s)=>s==="[data-wypelnij]"?[nip]:[],
    querySelector:()=>null,
    getElementById:(id)=>id==="nabywca_nazwa"?nazwa:null,
    documentElement:el(),body:el(),forms:[]};
  const w={matchMedia:()=>({matches:true,addEventListener(){}}),addEventListener(){}};
  vm.runInNewContext(fs.readFileSync(process.argv[2],"utf8"),{document:doc,window:w,location:{hash:""},history:{},setTimeout,crypto:{},navigator:{},localStorage:{getItem(){return null}},console});
  nip.value="2222222222";
  zd["change"].forEach(f=>f({target:nip}));
  return nazwa.value;
}
console.log(JSON.stringify([przebieg("Firma A"), przebieg("Ręczna")]));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="test wymaga Node.js")
def test_zmiana_nip_wymienia_nazwe_wstawiona_przez_serwer(tmp_path: Path):
    skrypt = tmp_path / "ui_wypelnij.js"
    skrypt.write_text(_SKRYPT, encoding="utf-8")
    bieg = subprocess.run(
        ["node", str(skrypt), str(_UI_JS)],
        capture_output=True, text=True, encoding="utf-8", check=True, timeout=60,
    )
    po_zmianie_z_serwera, po_zmianie_recznej = json.loads(bieg.stdout)
    # Nazwa „Firma A” wstawiona przez serwer idzie za nowym NIP-em na „Firma B”. Bez zapamiętania przy starcie
    # skrypt uznaje ją za ręczną i zostawia „Firma A” przy kontrahencie B.
    assert po_zmianie_z_serwera == "Firma B"
    # Nazwa wpisana ręcznie („Ręczna”) nie jest z listy, więc zostaje po zmianie NIP-u.
    assert po_zmianie_recznej == "Ręczna"

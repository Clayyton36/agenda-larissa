"""QR Code Pix (BR Code / EMV) - cobranca estatica com valor.
Sem conta de banco aqui: o QR so aponta para a chave Pix cadastrada."""
import re
import unicodedata

import qrcode
import qrcode.image.svg


def _limpa(txt, tamanho):
    """Maiusculas, sem acento, so letras/numeros/espaco (exigencia do QR Pix)."""
    t = unicodedata.normalize("NFKD", txt or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^A-Za-z0-9 ]", "", t).upper().strip()
    return (t or "PIX")[:tamanho]


def _crc16(s):
    """CRC16-CCITT (polinomio 0x1021, inicio 0xFFFF) - exigido pelo BR Code."""
    crc = 0xFFFF
    for b in s.encode("utf-8"):
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def _emv(campo, valor):
    return f"{campo}{len(valor):02d}{valor}"


def payload_pix(chave, nome, cidade, valor=None, txid="***"):
    """Monta o codigo 'copia e cola' do Pix com valor fixo (QR estatico)."""
    chave = re.sub(r"\s", "", chave or "")
    if not chave:
        raise ValueError("chave Pix vazia")
    p = _emv("00", "01")                                   # versao
    p += _emv("26", _emv("00", "br.gov.bcb.pix")           # conta: chave Pix
                   + _emv("01", chave))
    p += _emv("52", "0000")                                # categoria
    p += _emv("53", "986")                                 # moeda: real
    if valor is not None:
        p += _emv("54", f"{valor:.2f}")                    # valor
    p += _emv("58", "BR")                                  # pais
    p += _emv("59", _limpa(nome, 25))                      # nome de quem recebe
    p += _emv("60", _limpa(cidade, 15))                    # cidade
    p += _emv("62", _emv("05", txid))                      # identificador
    p += "6304"
    return p + _crc16(p)


def qr_code_svg(payload):
    """QR do codigo Pix como SVG (leve, sem precisar de imagem)."""
    img = qrcode.make(payload, image_factory=qrcode.image.svg.SvgPathImage,
                      box_size=10, border=2)
    svg = img.to_string(encoding="unicode")
    return svg.replace("<svg ", '<svg style="width:210px;height:210px" ', 1)

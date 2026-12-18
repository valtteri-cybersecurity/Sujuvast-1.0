"""Write the scenario tables of the cost model as Markdown."""

import json
import sys

VARIANTS = (
    ("v1_mfa_only", "S1 – Sujuvast 1.0 nykytoteutus (vain MFA-siemenet salattu)"),
    ("alias_plain_naive", "S2a – Alias-malli, alias selväkielinen, vapaatekstit salattu, optimoimaton"),
    ("alias_plain_optimized", "S2b – Alias-malli, alias selväkielinen, vapaatekstit salattu, optimoitu"),
    ("alias_encrypted_naive", "S3a – Alias-malli, alias salattu, optimoimaton"),
    ("alias_encrypted_optimized", "S3b – Alias-malli, alias salattu, optimoitu"),
    ("nimimalli_naive", "S4a – Nimimalli, optimoimaton"),
    ("nimimalli_optimized", "S4b – Nimimalli, optimoitu (kenttäkohtaiset kirjekuoret)"),
    ("nimimalli_optimized_grouped", "S4c – Nimimalli, optimoitu ja ryhmitetyt kirjekuoret"),
    ("mixed_70_alias_30_nimimalli_naive", "S5a – Molemmat profiilit (70 % Alias salattuna, 30 % Nimimalli), optimoimaton"),
    ("mixed_70_alias_30_nimimalli_optimized", "S5b – Molemmat profiilit (70 % / 30 %), optimoitu"),
)
LOADS = (("light", "Kevyt"), ("normal", "Normaali"), ("heavy", "Raskas"))


def money(value):
    text = "{:,.2f}".format(value)
    return text.replace(",", " ")


def count(value):
    text = "{:,}".format(value)
    return text.replace(",", " ")


def main():
    with open(sys.argv[1]) as handle:
        data = json.load(handle)
    scenarios = data["scenarios"]
    lines = []
    for variant, title in VARIANTS:
        lines.append("### " + title)
        lines.append("")
        lines.append(
            "| Org. | Kevyt: pyyntöä/kk | Kevyt: USD/kk | Normaali: pyyntöä/kk | Normaali: USD/kk "
            "| Normaali: USD/v | Normaali: USD/org/kk | Raskas: pyyntöä/kk | Raskas: USD/kk | Raskas: USD/org/kk |"
        )
        lines.append("| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        light = scenarios["light/" + variant]
        normal = scenarios["normal/" + variant]
        heavy = scenarios["heavy/" + variant]
        for index in range(len(normal)):
            lines.append(
                "| "
                + count(normal[index]["organizations"])
                + " | "
                + count(light[index]["requests_per_month"])
                + " | "
                + money(light[index]["total_usd_month_with_free_tier"])
                + " | "
                + count(normal[index]["requests_per_month"])
                + " | "
                + money(normal[index]["total_usd_month_with_free_tier"])
                + " | "
                + money(normal[index]["total_usd_year_with_free_tier"])
                + " | "
                + "{:.4f}".format(normal[index]["usd_per_organization_month"])
                + " | "
                + count(heavy[index]["requests_per_month"])
                + " | "
                + money(heavy[index]["total_usd_month_with_free_tier"])
                + " | "
                + "{:.4f}".format(heavy[index]["usd_per_organization_month"])
                + " |"
            )
        lines.append("")

    lines.append("### Pyyntömäärät organisaatiota kohden kuukaudessa")
    lines.append("")
    lines.append("| Muunnelma | Kevyt | Normaali | Raskas |")
    lines.append("| --- | ---: | ---: | ---: |")
    per_org = data["requests_per_organization_month"]
    for name in sorted(per_org["normal"]):
        lines.append(
            "| `"
            + name
            + "` | "
            + count(per_org["light"][name])
            + " | "
            + count(per_org["normal"][name])
            + " | "
            + count(per_org["heavy"][name])
            + " |"
        )
    lines.append("")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

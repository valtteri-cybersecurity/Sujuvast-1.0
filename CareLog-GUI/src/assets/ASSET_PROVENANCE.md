# Sujuvast asset provenance

## Official graphical assets

The authoritative source for the Sujuvast brand and floral artwork is the project-owned asset package supplied in `docs/Sujuvast-GUI/assets/`. These assets were provided specifically for this application. No third-party stock-image license is asserted by this document.

The supplied RGBA files were inspected with PIL and NumPy. None had an opaque white canvas. Fully transparent RGB values were cleared, negligible alpha noise was removed, and transparent padding was trimmed while retaining soft natural edges. No screenshots are used as interface backgrounds.

| Output | Source and processing |
| --- | --- |
| `branding/heart-gold.png` | Official `assets/branding/heart-gold.png`; transparency cleanup and trimming. |
| `branding/sujuvast-logo-burgundy.png` | Official `assets/branding/sujuvast-logo-burgundy.png`; transparency cleanup and trimming. |
| `branding/sujuvast-logo-gold.png` | Derived from the official burgundy logo. Only dark burgundy wordmark pixels were recolored with the `#FFE373` to `#E29E18` gradient. The official gold heart, swoop, and alpha channel were preserved. |
| `flowers/lily-with-buds.webp` | Official `assets/flowers/lily-with-buds.png`; transparency cleanup and trimming, then resized from 1234×1244 to 640×645. |
| `flowers/lily-bouquet.png` | Official `assets/flowers/lily-bouquet.png`; transparency cleanup and trimming. Not used by the application. |
| `flowers/lily-mirrored.png` | Official `assets/flowers/lily-mirrored.png`; transparency cleanup and trimming. Not used by the application. |
| `flowers/lily-open-left.webp` | Official `assets/flowers/lily-mirrored.png`, crop `(0, 90, 724, 928)`; haze removal, then resized to 480×556. |
| `flowers/lily-open-right.webp` | Official `assets/flowers/lily-mirrored.png`, crop `(724, 93, 1448, 940)`; haze removal, then resized to 480×562. |
| `decorations/gold-swoop.webp` | Official `assets/decorations/gold-swoop.png`; transparency cleanup and trimming, then resized from 1988×274 to 640×88. |

`decorations/GoldSwoop.tsx` and `decorations/HeartOutline.tsx` are accessible React wrappers around the official artwork.

## Web optimization

The `.webp` files were encoded with Pillow 10.2.0 (WebP quality 90, alpha quality 100, method 6) and resized with Lanczos resampling. Except for the two open lilies, each was converted from the processed PNG of the same name in commit `8214aa8`.

Haze removal for the open lilies limits the alpha channel to the solid artwork (alpha 224 or higher, with isolated specks removed), grown by a few pixels and blurred to keep soft edges. Branding files under `branding/` were not re-encoded or resized.

## Reference-derived display lettering

The two display-heading assets were derived from project-owned approved reference screenshots, not from external image sources:

- `decorations/desktop-tervetuloa-heading.webp`: `Sujuvast – Tervetuloa kotiin.png`, crop `(570, 95, 1148, 270)`; kept at 1132×344.
- `decorations/mobile-kirjaudu-heading.webp`: `Sujuvast-kirjautumisnäkymä kukkakoristein.png`, adjusted crop `(110, 185, 795, 420)` to include the complete swoop and exclude the header flower; resized from 1402×470 to 720×241.

Both were processed with smooth color-distance alpha matting and color decontamination against their local cream backgrounds. A small non-text artifact at the mobile crop's upper-right edge was excluded. The accessible HTML headings retain their Finnish text independently of these decorative images.

## Public home page hero (GUI-PUBLIC-01)

- `decorations/public-hero-laptop.webp`: the owner's approved mockup (omistajan hyväksymä mallikuva, synteettinen sisältö) `docs/Sujuvast-GUI/desktop/Sujuvast Hero_ Seamless Workday Management.png` (1448×1086), crop `(598, 84, 1448, 512)`, kept at 850×428. The edges were faded into transparency with a smoothstep alpha ramp (left 110 px, right 40 px, top 70 px, bottom 46 px) so the scene blends into the cream page. Encoded with Pillow 10.2.0 (WebP quality 86, alpha quality 90, method 6), 38 kB. Every name and figure on the laptop screen is synthetic.
- Update (signed-in home alignment): the laptop screen area of the mockup, `(752, 121)–(1288, 434)`, was replaced before the crop with a real screenshot of the finished signed-in home page (development preview, synthetic data, 1440×841, Chromium via Playwright), resized to 536×313 with Lanczos. The rest of the mockup scene is unchanged. Same crop, alpha ramp and encoding; 36 kB. The marketing image now shows the actual interface, including Luo käynti in the sidebar.

## Locally hosted fonts

The following fonts are redistributed under the **SIL Open Font License, Version 1.1**. The complete license texts are included beside the font files.

| Local files | Upstream source | License |
| --- | --- | --- |
| `PlayfairDisplay-Bold.woff2`, `PlayfairDisplay-BoldItalic.woff2` | Playfair Display, Google Fonts distribution (`fonts.gstatic.com/s/playfairdisplay/v40/`) | `PlayfairDisplay-OFL.txt`; SIL OFL 1.1 |
| `PlusJakartaSans-Regular.woff2`, `PlusJakartaSans-SemiBold.woff2`, `PlusJakartaSans-Bold.woff2`, `PlusJakartaSans-ExtraBold.woff2` | Plus Jakarta Sans, Google Fonts distribution (`fonts.gstatic.com/s/plusjakartasans/v12/`) | `PlusJakartaSans-OFL.txt`; SIL OFL 1.1 |

The Plus Jakarta Sans WOFF2 supplied by Google Fonts is a variable font shared by the requested weight declarations. Files are stored locally under the requested weight-specific names. The application makes no runtime requests to Google Fonts or other external font providers.

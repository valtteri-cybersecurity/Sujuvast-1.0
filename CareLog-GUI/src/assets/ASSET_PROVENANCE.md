# Sujuvast asset provenance

## Official graphical assets

The authoritative source for the Sujuvast brand and floral artwork is the project-owned asset package supplied in `docs/Sujuvast-GUI/assets/`. These assets were provided specifically for this application. No third-party stock-image license is asserted by this document.

The supplied RGBA files were inspected with PIL and NumPy. None had an opaque white canvas. Fully transparent RGB values were cleared, negligible alpha noise was removed, and transparent padding was trimmed while retaining soft natural edges. No screenshots are used as interface backgrounds.

| Output | Source and processing |
| --- | --- |
| `branding/heart-gold.png` | Official `assets/branding/heart-gold.png`; transparency cleanup and trimming. |
| `branding/sujuvast-logo-burgundy.png` | Official `assets/branding/sujuvast-logo-burgundy.png`; transparency cleanup and trimming. |
| `branding/sujuvast-logo-gold.png` | Derived from the official burgundy logo. Only dark burgundy wordmark pixels were recolored with the `#FFE373` to `#E29E18` gradient. The official gold heart, swoop, and alpha channel were preserved. |
| `flowers/lily-with-buds.png` | Official `assets/flowers/lily-with-buds.png`; transparency cleanup and trimming. |
| `flowers/lily-bouquet.png` | Official `assets/flowers/lily-bouquet.png`; transparency cleanup and trimming. |
| `flowers/lily-mirrored.png` | Official `assets/flowers/lily-mirrored.png`; transparency cleanup and trimming. |
| `flowers/lily-open-left.png` | Left half of the official mirrored lily artwork, followed by transparent trimming. |
| `flowers/lily-open-right.png` | Right half of the official mirrored lily artwork, followed by transparent trimming. |
| `decorations/gold-swoop.png` | Official `assets/decorations/gold-swoop.png`; transparency cleanup and trimming. |

`decorations/GoldSwoop.tsx` and `decorations/HeartOutline.tsx` are accessible React wrappers around the official PNG artwork.

## Reference-derived display lettering

The two display-heading assets were derived from project-owned approved reference screenshots, not from external image sources:

- `decorations/desktop-tervetuloa-heading.png`: `Sujuvast – Tervetuloa kotiin.png`, crop `(570, 95, 1148, 270)`.
- `decorations/mobile-kirjaudu-heading.png`: `Sujuvast-kirjautumisnäkymä kukkakoristein.png`, adjusted crop `(110, 185, 795, 420)` to include the complete swoop and exclude the header flower.

Both were processed with smooth color-distance alpha matting and color decontamination against their local cream backgrounds. A small non-text artifact at the mobile crop's upper-right edge was excluded. The accessible HTML headings retain their Finnish text independently of these decorative images.

## Locally hosted fonts

The following fonts are redistributed under the **SIL Open Font License, Version 1.1**. The complete license texts are included beside the font files.

| Local files | Upstream source | License |
| --- | --- | --- |
| `PlayfairDisplay-Bold.woff2`, `PlayfairDisplay-BoldItalic.woff2` | Playfair Display, Google Fonts distribution (`fonts.gstatic.com/s/playfairdisplay/v40/`) | `PlayfairDisplay-OFL.txt`; SIL OFL 1.1 |
| `PlusJakartaSans-Regular.woff2`, `PlusJakartaSans-SemiBold.woff2`, `PlusJakartaSans-Bold.woff2`, `PlusJakartaSans-ExtraBold.woff2` | Plus Jakarta Sans, Google Fonts distribution (`fonts.gstatic.com/s/plusjakartasans/v12/`) | `PlusJakartaSans-OFL.txt`; SIL OFL 1.1 |

The Plus Jakarta Sans WOFF2 supplied by Google Fonts is a variable font shared by the requested weight declarations. Files are stored locally under the requested weight-specific names. The application makes no runtime requests to Google Fonts or other external font providers.

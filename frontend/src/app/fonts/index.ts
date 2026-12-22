import localFont from "next/font/local";

// Archivo (SIL OFL, see OFL.txt) with its weight and width axes, in Google's two subsets. The
// extended subset is listed first in the font stack: its unicode-range keeps it to its own letters.
export const archivoExt = localFont({
  src: "./archivo-latin-ext.woff2",
  weight: "400 700",
  variable: "--font-archivo-ext",
  adjustFontFallback: false,
  preload: false,
  declarations: [
    { prop: "font-stretch", value: "62% 125%" },
    { prop: "unicode-range", value: "U+0100-02BA, U+1E00-1E9F" },
  ],
});

export const archivo = localFont({
  src: "./archivo-latin.woff2",
  weight: "400 700",
  variable: "--font-archivo",
  declarations: [{ prop: "font-stretch", value: "62% 125%" }],
});

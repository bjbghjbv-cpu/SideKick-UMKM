import 'package:material_ui/material_ui.dart';

/// Tokens decoded from "SIDEKICK - High Fidelity (iOS).fig" (docs/figma_hifi_notes.md): warm cream + brown ink + mint green.
/// Old token names are kept (screens use them); values now come from the high-fidelity file.
/// Added beyond Figma, named: [error] is Figma status red; [focus] is a darker green so the ring reads on mint and cream.
class Tok {
  // Text (Figma variables teks/*)
  static const ink = Color(0xFF3B2A20); // teks/utama
  static const sub = Color(0xFF6F5E52); // teks/kedua
  static const hint = Color(0xFF766657); // teks/ketiga, darkened from Figma #A09184 (2.9:1): 5.5:1 on white, 4.7:1 on the darkest surface used (group), for placeholders and captions
  static const white = Color(0xFFFFFFFF); // teks/balik, latar/permukaan
  // Surfaces and lines
  static const canvas = Color(0xFFFBF4E8); // latar/kanvas
  static const chatBg = canvas;
  static const surface2 = Color(0xFFF7EEDF); // netral/100 as used by chips, segments
  static const group = Color(0xFFF6ECDD); // latar/grup
  static const divider = Color(0xFFEFE4D3); // garis/pemisah, card strokes
  static const line = Color(0xFFE0CDB3); // netral/300: decorative card strokes only
  static const inputLine = Color(0xFF948572); // input and radio strokes: non-text contrast >= 3:1 (3.6 on white, 3.3 on cream); Figma's pale line was 1.5:1
  // Brand
  static const brown900 = Color(0xFF4A3426); // cokelat/900: button label, dark pill
  static const brown700 = Color(0xFF7A5238); // cokelat/700
  static const green = Color(0xFF1E9E55); // hijau/600: progress, radio, links (fills only)
  static const greenText = Color(0xFF187A45); // status/hijau darkened from Figma #1E8A4F (4.4:1 on white, 3.7 on mint): 5.4:1 on white, 4.6:1 on mint/cream/group
  static const mint = Color(0xFFDDF5E6); // hijau/100
  static const mintStroke = Color(0xFF8FD3AC); // outline button stroke
  static const mintLine = Color(0xFFA8E2BE); // hijau/300
  static const greenBg = Color(0xFFD8F3E2); // status/hijau-latar
  static const warnText = Color(0xFFD2544A); // status/merah-muda
  static const warnBg = Color(0xFFFFE6E3); // status/merah-muda-latar
  static const error = Color(0xFFD23434); // status/merah (5.0:1 on white)
  static const errorBg = Color(0xFFFFDCDC); // status/merah-latar
  static const focus = Color(0xFF167A43); // not in Figma: focus ring, darker green (5.5:1 on white)
  // Previous names, now mint (the old lavender accent is gone with the purple mascot)
  static const lavender = mint;
  static const lavenderStroke = mintLine;
  // Glass button fills, Figma Tombol/Gaya: mint 30% + white highlight, resolved over white
  static const btnTop = Color(0xFFC6ECD7);
  static const btnBottom = Color(0xFF93D9B2); // mint at ~55%: 30% left the button edge below 1.3:1 against the mint frame
  static const bgMintTop = Color(0xFFD9F2E2); // 01.4 frame gradient start
  static const bgCreamTop = Color(0xFFFFF8EC); // 02.x frame gradient start
  static const bgGreenTop = Color(0xFFBFE6CF); // 03.x frame gradient start (Figma #86CDA5 -> #CDEED9 -> cream; lightened so ink text keeps >= 7:1)
  static const bgGreenBottom = Color(0xFFFBF3E6); // 03.x frame gradient end

  static const s4 = 4.0, s8 = 8.0, s12 = 12.0, s16 = 16.0, s20 = 20.0, s24 = 24.0, s32 = 32.0;
  static const rInput = 12.0, rButton = 14.0, rCard = 20.0, rBubble = 18.0, rPill = 100.0;
  static const phoneBreakpoint = 840.0;
  /// Reading column on wide screens: Figma is a 390 phone; desktop keeps a centred column, not a stretched layout.
  static const readWidth = 480.0;
}

/// Display face of the Figma file is Plus Jakarta Sans ExtraBold. The font file is not in the repo (no network),
/// so Inter Bold stands in; adding PlusJakartaSans to pubspec and setting [displayFamily] switches every title at once.
const displayFamily = 'Inter';

TextStyle tsDisplay(double size, [Color c = Tok.brown900]) =>
    TextStyle(fontFamily: displayFamily, fontSize: size, fontWeight: FontWeight.w800, color: c, height: 1.2, letterSpacing: 0);

TextStyle ts(double size, FontWeight w, [Color c = Tok.ink]) =>
    TextStyle(fontFamily: 'Inter', fontSize: size, fontWeight: w, color: c, height: 1.4, letterSpacing: 0);

/// The one button look (radius 14, Figma Tombol; 52 px / 17 pt for the glass main action, 48 px / 15 pt in dense rows). With [glass] the fill is drawn by the wrapper (gradient + shadow),
/// so the style itself is transparent. Raw FilledButton/OutlinedButton get the solid equivalent.
ButtonStyle buttonStyle({required bool filled, bool glass = false}) => ButtonStyle(
      minimumSize: WidgetStatePropertyAll(Size(64, glass ? 52 : 48)), // dense rows keep 48; the main action is the 52 px Figma button
      elevation: const WidgetStatePropertyAll(0),
      shadowColor: const WidgetStatePropertyAll(Color(0x00000000)),
      shape: WidgetStatePropertyAll(RoundedRectangleBorder(borderRadius: BorderRadius.circular(Tok.rButton))),
      textStyle: WidgetStatePropertyAll(ts(glass ? 17 : 15, FontWeight.w600)),
      backgroundColor: WidgetStateProperty.resolveWith((s) {
        if (glass) return const Color(0x00000000);
        if (s.contains(WidgetState.disabled)) return filled ? Tok.surface2 : Tok.white;
        return filled ? Tok.btnBottom : Tok.white;
      }),
      foregroundColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.disabled) ? Tok.sub : (filled ? Tok.brown900 : Tok.ink)),
      side: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.focused)
          ? const BorderSide(color: Tok.focus, width: 3)
          : (filled ? (glass ? BorderSide.none : const BorderSide(color: Tok.white, width: 1.2)) : const BorderSide(color: Tok.mintStroke, width: 1.2))),
      overlayColor: WidgetStatePropertyAll(Tok.green.withValues(alpha: .10)),
    );

/// Destructive confirm button: danger red with white text (7:1), same 48 px shape as every other button.
ButtonStyle dangerButtonStyle() => buttonStyle(filled: true).copyWith(
      backgroundColor: const WidgetStatePropertyAll(Tok.error),
      foregroundColor: const WidgetStatePropertyAll(Tok.white),
    );

ThemeData buildTheme() {
  final scheme = ColorScheme.fromSeed(seedColor: Tok.green, brightness: Brightness.light).copyWith(
      primary: Tok.green, onPrimary: Tok.white, surface: Tok.white, onSurface: Tok.ink, error: Tok.error,
      // Seed-derived tints are greenish grey; pin every role Material reads for lines, icons and containers.
      onSurfaceVariant: Tok.sub, outline: Tok.line, outlineVariant: Tok.divider, surfaceTint: const Color(0x00000000),
      secondaryContainer: Tok.mint, onSecondaryContainer: Tok.ink, surfaceContainerHighest: Tok.surface2);
  OutlineInputBorder b(Color c, [double w = 1]) =>
      OutlineInputBorder(borderRadius: BorderRadius.circular(Tok.rInput), borderSide: BorderSide(color: c, width: w));
  final text = Typography.material2021().black.apply(fontFamily: 'Inter', bodyColor: Tok.ink, displayColor: Tok.ink);
  TextStyle? z(TextStyle? t) => t?.copyWith(letterSpacing: 0);
  return ThemeData(
    useMaterial3: true,
    fontFamily: 'Inter',
    visualDensity: VisualDensity.standard, // web/desktop default is compact, which made 48 px buttons 40 px
    textTheme: TextTheme(
      displayLarge: z(text.displayLarge), displayMedium: z(text.displayMedium), displaySmall: z(text.displaySmall),
      headlineLarge: z(text.headlineLarge), headlineMedium: z(text.headlineMedium), headlineSmall: z(text.headlineSmall),
      titleLarge: z(text.titleLarge), titleMedium: z(text.titleMedium), titleSmall: z(text.titleSmall),
      bodyLarge: z(text.bodyLarge), bodyMedium: z(text.bodyMedium), bodySmall: z(text.bodySmall),
      labelLarge: z(text.labelLarge), labelMedium: z(text.labelMedium), labelSmall: z(text.labelSmall),
    ),
    iconTheme: const IconThemeData(color: Tok.ink),
    dividerTheme: const DividerThemeData(color: Tok.divider, thickness: 1, space: 1),
    filledButtonTheme: FilledButtonThemeData(style: buttonStyle(filled: true)),
    outlinedButtonTheme: OutlinedButtonThemeData(style: buttonStyle(filled: false)),
    colorScheme: scheme,
    scaffoldBackgroundColor: Tok.canvas,
    focusColor: Tok.focus.withValues(alpha: .12),
    dividerColor: Tok.divider,
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: Tok.white,
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 16),
      hintStyle: ts(16, FontWeight.w400, Tok.hint),
      border: b(Tok.inputLine),
      enabledBorder: b(Tok.inputLine),
      focusedBorder: b(Tok.focus, 2),
      errorBorder: b(Tok.error),
      focusedErrorBorder: b(Tok.error, 2),
      errorStyle: ts(12, FontWeight.w500, Tok.error),
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: Tok.white,
      indicatorColor: Tok.mint,
      surfaceTintColor: const Color(0x00000000),
      labelTextStyle: WidgetStateProperty.resolveWith((s) => ts(11, FontWeight.w600, s.contains(WidgetState.selected) ? Tok.brown700 : Tok.sub)),
      iconTheme: WidgetStateProperty.resolveWith((s) => IconThemeData(color: s.contains(WidgetState.selected) ? Tok.brown700 : Tok.sub)),
    ),
    navigationRailTheme: NavigationRailThemeData(
      backgroundColor: Tok.white,
      indicatorColor: Tok.mint,
      selectedLabelTextStyle: ts(11, FontWeight.w600, Tok.brown700),
      unselectedLabelTextStyle: ts(11, FontWeight.w600, Tok.sub),
      selectedIconTheme: const IconThemeData(color: Tok.brown700),
      unselectedIconTheme: const IconThemeData(color: Tok.sub),
    ),
    chipTheme: ChipThemeData(
      selectedColor: Tok.mint,
      backgroundColor: Tok.white,
      checkmarkColor: Tok.greenText,
      side: const BorderSide(color: Tok.line),
      shape: const StadiumBorder(),
      labelStyle: ts(13, FontWeight.w500),
    ),
    textSelectionTheme: const TextSelectionThemeData(cursorColor: Tok.green),
    bottomSheetTheme: const BottomSheetThemeData(
        backgroundColor: Tok.white, surfaceTintColor: Color(0x00000000), clipBehavior: Clip.antiAlias, shape: RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(Tok.rCard)))),
    dialogTheme: DialogThemeData(backgroundColor: Tok.white, shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(Tok.rCard))),
    snackBarTheme: SnackBarThemeData(
        backgroundColor: Tok.brown900, contentTextStyle: ts(14, FontWeight.w500, Tok.white), behavior: SnackBarBehavior.floating),
  );
}

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../core/theme.dart';
import 'mascot.dart';

/// Screen background: vertical gradient from the Figma frame (mint on onboarding, cream on product screens).
class Backdrop extends StatelessWidget {
  const Backdrop({super.key, required this.child, this.top = Tok.bgCreamTop, this.bottom = Tok.white});
  final Widget child;
  final Color top, bottom;
  @override
  Widget build(BuildContext context) => DecoratedBox(
        decoration: BoxDecoration(gradient: LinearGradient(begin: Alignment.topCenter, end: Alignment.bottomCenter, colors: [top, bottom])),
        child: child,
      );
}

/// Figma "Tombol": 52 px glass button, mint fill with a white highlight, white hairline and a soft green shadow.
class _Glass extends StatelessWidget {
  const _Glass({required this.enabled, required this.outline, required this.child});
  final bool enabled, outline;
  final Widget child;
  @override
  Widget build(BuildContext context) => DecoratedBox(
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(Tok.rButton),
          gradient: LinearGradient(begin: Alignment.topCenter, end: Alignment.bottomCenter, colors: [
            if (!enabled) ...[Tok.surface2, Tok.surface2] else if (outline) ...[const Color(0x8CFFFFFF), const Color(0x38FFFFFF)] else ...[Tok.btnTop, Tok.btnBottom],
          ]),
          boxShadow: enabled && !outline ? [BoxShadow(color: Tok.green.withValues(alpha: .22), blurRadius: 20, offset: const Offset(0, 8))] : null,
        ),
        child: child,
      );
}

class PrimaryButton extends StatelessWidget {
  const PrimaryButton(this.label, {super.key, required this.onPressed, this.busy = false, this.focusNode, this.trailing});
  final FocusNode? focusNode;
  final IconData? trailing; // Figma "Lanjutkan ›": the chevron is an icon, the label stays plain text
  final String label;
  final VoidCallback? onPressed;
  final bool busy;
  @override
  Widget build(BuildContext context) => SizedBox(
        width: double.infinity,
        child: _Glass(
          enabled: onPressed != null && !busy,
          outline: false,
          child: FilledButton(
            focusNode: focusNode,
            style: buttonStyle(filled: true, glass: true),
            onPressed: busy ? null : onPressed,
            child: busy
                ? const SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2.5, color: Tok.brown900))
                : (trailing == null ? Text(label) : Row(mainAxisSize: MainAxisSize.min, children: [Text(label), const SizedBox(width: 6), ExcludeSemantics(child: Icon(trailing, size: 22))])),
          ),
        ),
      );
}

class SecondaryButton extends StatelessWidget {
  const SecondaryButton(this.label, {super.key, required this.onPressed});
  final String label;
  final VoidCallback? onPressed;
  @override
  Widget build(BuildContext context) => SizedBox(
      width: double.infinity,
      child: _Glass(enabled: onPressed != null, outline: true, child: OutlinedButton(style: buttonStyle(filled: false, glass: true), onPressed: onPressed, child: Text(label))));
}

class LinkButton extends StatelessWidget {
  const LinkButton(this.label, {super.key, required this.onPressed, this.align = Alignment.center, this.semanticLabel});
  final String label;
  final String? semanticLabel; // distinct accessible name when several identical labels share a screen
  final VoidCallback? onPressed;
  final Alignment align;
  @override
  Widget build(BuildContext context) => Align(
        alignment: align,
        child: TextButton(
          style: ButtonStyle(
            minimumSize: const WidgetStatePropertyAll(Size(48, 48)),
            foregroundColor: const WidgetStatePropertyAll(Tok.greenText),
            textStyle: WidgetStatePropertyAll(ts(14, FontWeight.w600)),
            side: WidgetStateProperty.resolveWith(
                (s) => s.contains(WidgetState.focused) ? const BorderSide(color: Tok.focus, width: 2) : null),
          ),
          onPressed: onPressed,
          child: Text(label, semanticsLabel: semanticLabel),
        ),
      );
}

/// Visible label above a 44+ px input; error text under the field.
class LabeledField extends StatelessWidget {
  const LabeledField({
    super.key,
    required this.label,
    required this.controller,
    this.hint,
    this.error,
    this.helper,
    this.obscure = false,
    this.keyboard,
    this.maxLines = 1,
    this.action = TextInputAction.next,
    this.onSubmitted,
    this.onChanged,
    this.autofill,
    this.formatters,
    this.fieldKey,
  });
  final String label;
  final TextEditingController controller;
  final String? hint, error, helper;
  final bool obscure;
  final TextInputType? keyboard;
  final int maxLines;
  final TextInputAction action;
  final VoidCallback? onSubmitted;
  final ValueChanged<String>? onChanged;
  final Iterable<String>? autofill;
  final List<TextInputFormatter>? formatters;
  final Key? fieldKey;

  @override
  Widget build(BuildContext context) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        ExcludeSemantics(child: Text(label, style: ts(13, FontWeight.w600, Tok.sub))), // the field below carries this name
        const SizedBox(height: 6),
        Semantics(label: label, child: TextField(
          key: fieldKey,
          controller: controller,
          obscureText: obscure,
          keyboardType: keyboard ?? (maxLines > 1 ? TextInputType.multiline : null),
          minLines: maxLines > 1 ? (maxLines < 3 ? maxLines : 3) : 1,
          maxLines: maxLines,
          textInputAction: maxLines > 1 ? TextInputAction.newline : action,
          onSubmitted: onSubmitted == null ? null : (_) => onSubmitted!(),
          onChanged: onChanged,
          autofillHints: autofill,
          inputFormatters: formatters,
          style: ts(16, FontWeight.w400),
          decoration: InputDecoration(hintText: hint, errorText: error, helperText: helper, helperMaxLines: 4, errorMaxLines: 4, helperStyle: ts(12, FontWeight.w400, Tok.sub)),
        )),
      ]);
}

/// Inline message (error / info). Uses text + icon, never color alone.
class Notice extends StatelessWidget {
  const Notice(this.text, {super.key, this.error = true, this.action, this.actionLabel});
  final String text;
  final bool error;
  final VoidCallback? action;
  final String? actionLabel;
  @override
  Widget build(BuildContext context) => Semantics(
        liveRegion: true,
        child: Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
              color: error ? Tok.warnBg : Tok.mint,
              border: Border.all(color: error ? Tok.error : Tok.mintLine, width: error ? 1.5 : 1.2),
              borderRadius: BorderRadius.circular(Tok.rCard)),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Icon(error ? Icons.error_outline : Icons.info_outline, size: 20, color: error ? Tok.error : Tok.greenText),
              const SizedBox(width: 8),
              Expanded(child: Text(text, style: ts(13, FontWeight.w500, error ? const Color(0xFF9E2222) : Tok.ink))),
            ]),
            if (action != null) LinkButton(actionLabel ?? 'Coba lagi', onPressed: action, align: Alignment.centerLeft),
          ]),
        ),
      );
}

/// Figma "Lencana": 24 px pill. dark = filled brown, else neutral cream.
class Pill extends StatelessWidget {
  const Pill(this.text, {super.key, this.dark = false});
  final String text;
  final bool dark;
  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
        decoration: BoxDecoration(color: dark ? Tok.brown900 : Tok.surface2, borderRadius: BorderRadius.circular(Tok.rPill), border: dark ? null : Border.all(color: Tok.line)),
        child: Text(text, style: ts(12, FontWeight.w600, dark ? Tok.white : Tok.brown700)),
      );
}

/// Screen scaffold: back header (48x48 target) + centered column, readable on 390 and 1440.
class ScreenFrame extends StatelessWidget {
  const ScreenFrame({super.key, required this.title, this.subtitle, required this.child, this.onBack, this.maxWidth = Tok.readWidth, this.showBack = true, this.actions = const [], this.top = Tok.bgCreamTop, this.large = false, this.backLabel});
  final List<Widget> actions;
  /// Figma iOS large title (01.5, 01.7): back chevron + label, then a 34 pt bold title with the subtitle under it.
  final bool large;
  final String? backLabel;
  final String title;
  final String? subtitle;
  final Widget child;
  final VoidCallback? onBack;
  final double maxWidth;
  final bool showBack;
  final Color top;
  @override
  Widget build(BuildContext context) => Scaffold(
        backgroundColor: Tok.white,
        body: Backdrop(
          top: top,
          child: SafeArea(
            child: Center(
              child: ConstrainedBox(
                constraints: BoxConstraints(maxWidth: maxWidth),
                child: Column(children: [
                  if (large) ...[
                    Padding(
                      padding: const EdgeInsets.fromLTRB(Tok.s8, 4, Tok.s20, 0),
                      child: Row(children: [
                        TextButton.icon(
                          onPressed: onBack ?? () => Navigator.of(context).maybePop(),
                          style: ButtonStyle(
                              minimumSize: const WidgetStatePropertyAll(Size(48, 48)),
                              foregroundColor: const WidgetStatePropertyAll(Tok.greenText),
                              side: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.focused) ? const BorderSide(color: Tok.focus, width: 2) : null)),
                          icon: const Icon(Icons.arrow_back_ios_new, size: 18),
                          label: Text(backLabel ?? 'Kembali', style: ts(17, FontWeight.w400, Tok.greenText)),
                        ),
                        const Spacer(),
                        ...actions,
                      ]),
                    ),
                    Padding(
                      padding: const EdgeInsets.fromLTRB(Tok.s20, 0, Tok.s20, Tok.s12),
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Semantics(header: true, child: Text(title, style: ts(34, FontWeight.w700).copyWith(height: 1.2))),
                          if (subtitle != null) Padding(padding: const EdgeInsets.only(top: 4), child: Text(subtitle!, style: ts(15, FontWeight.w400, Tok.sub))),
                        ]),
                      ),
                    ),
                  ] else
                  Padding(
                    padding: const EdgeInsets.fromLTRB(Tok.s12, 8, Tok.s20, 8),
                    child: Row(children: [
                      if (showBack)
                        IconButton(
                          tooltip: 'Kembali',
                          icon: const Icon(Icons.arrow_back_ios_new, size: 18),
                          onPressed: onBack ?? () => Navigator.of(context).maybePop(),
                          style: ButtonStyle(
                              minimumSize: const WidgetStatePropertyAll(Size(48, 48)),
                              backgroundColor: WidgetStatePropertyAll(Tok.white.withValues(alpha: .75)),
                              shape: const WidgetStatePropertyAll(CircleBorder(side: BorderSide(color: Tok.white))),
                              side: WidgetStateProperty.resolveWith(
                                  (s) => s.contains(WidgetState.focused) ? const BorderSide(color: Tok.focus, width: 2) : null)),
                        )
                      else
                        const SizedBox(width: 8),
                      const SizedBox(width: 6),
                      Expanded(
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Semantics(header: true, child: Text(title, style: ts(17, FontWeight.w700))),
                          if (subtitle != null) Text(subtitle!, style: ts(12, FontWeight.w400, Tok.sub)),
                        ]),
                      ),
                      ...actions,
                    ]),
                  ),
                  Expanded(child: child),
                ]),
              ),
            ),
          ),
        ),
      );
}

/// F14: a Pro feature on the Gratis plan. Explains honestly what is closed and what still works, instead of a dead button.
class ProLock extends StatelessWidget {
  const ProLock({super.key, required this.feature, required this.stays});
  final String feature, stays;
  @override
  Widget build(BuildContext context) => Semantics(
        container: true,
        child: Container(
          key: const Key('pro-lock'),
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(color: Tok.white, border: Border.all(color: Tok.mintLine, width: 1.5), borderRadius: BorderRadius.circular(Tok.rCard)),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            const ExcludeSemantics(child: Icon(Icons.lock_outline, size: 20, color: Tok.ink)),
            const SizedBox(width: 8),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('Fitur Pro: $feature', style: ts(13, FontWeight.w700)),
                const SizedBox(height: 2),
                Text('Paket Gratis tidak menjalankan ini. $stays Paket diatur oleh admin SIDEKICK; belum ada pembayaran di aplikasi.', style: ts(12, FontWeight.w400, Tok.sub)),
              ]),
            ),
          ]),
        ),
      );
}

/// Figma "Kartu": white, r20, hairline divider stroke, a very soft brown shadow. [tint] switches to the mint card (summary, mascot notes).
class SoftCard extends StatelessWidget {
  const SoftCard({super.key, required this.child, this.padding = const EdgeInsets.all(16), this.tint = false, this.margin});
  final Widget child;
  final EdgeInsetsGeometry padding;
  final EdgeInsetsGeometry? margin;
  final bool tint;
  @override
  Widget build(BuildContext context) => Container(
        width: double.infinity,
        margin: margin,
        padding: padding,
        decoration: BoxDecoration(
          color: tint ? Tok.mint : Tok.white,
          borderRadius: BorderRadius.circular(Tok.rCard),
          border: Border.all(color: tint ? Tok.mintLine : Tok.divider),
          boxShadow: [BoxShadow(color: Tok.brown900.withValues(alpha: .05), blurRadius: 16, offset: const Offset(0, 6))],
        ),
        child: child,
      );
}

/// Cards in one column on a phone, two on a wide screen (reading width stays readable instead of a stretched phone list).
class TwoUp extends StatelessWidget {
  const TwoUp({super.key, required this.children, this.gap = 12});
  final List<Widget> children;
  final double gap;
  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (context, box) {
        // one Wrap in both modes, so opening the side evidence panel (narrower column) never rebuilds the cards and loses their focus nodes
        final two = box.maxWidth >= Tok.phoneBreakpoint - 140 && children.length > 1;
        final w = two ? (box.maxWidth - gap) / 2 : box.maxWidth;
        return Wrap(spacing: gap, runSpacing: gap, children: [for (final c in children) SizedBox(width: w, child: c)]);
      });
}

/// Kiki + a mint speech card. The mascot box is a fixed square so a pose change never moves the text.
class KikiNote extends StatelessWidget {
  const KikiNote({super.key, required this.state, required this.pose, required this.text, this.size = 88, this.playOnMount = false, this.pulse = 0});
  final MascotState state;
  final bool playOnMount;
  final int pulse;
  final String pose;
  final String text;
  final double size;
  @override
  Widget build(BuildContext context) => Align(alignment: Alignment.centerLeft, child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 640), child: Row(crossAxisAlignment: CrossAxisAlignment.center, children: [
        Mascot(size: size, state: state, idlePose: pose, playOnMount: playOnMount, pulse: pulse),
        const SizedBox(width: 8),
        Expanded(
          child: Semantics(
            liveRegion: true,
            child: Container(
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(color: Tok.mint, border: Border.all(color: Tok.mintLine), borderRadius: BorderRadius.circular(Tok.rBubble)),
              child: Text(text, style: ts(14, FontWeight.w500)),
            ),
          ),
        ),
      ])));
}

/// Slim progress bar for a REAL count (steps done / steps total); never an invented percentage.
class StepBar extends StatelessWidget {
  const StepBar({super.key, required this.done, required this.total});
  final int done, total;
  @override
  Widget build(BuildContext context) => ClipRRect(
        borderRadius: BorderRadius.circular(3),
        child: Stack(children: [
          Container(height: 6, color: Tok.surface2),
          FractionallySizedBox(widthFactor: total == 0 ? 0 : (done / total).clamp(0, 1).toDouble(), child: Container(height: 6, color: Tok.green)),
        ]),
      );
}

/// Keeps a column of actions phone-wide on a desktop page, so a button never stretches across 1100 px.
class ActionWidth extends StatelessWidget {
  const ActionWidth({super.key, required this.child});
  final Widget child;
  @override
  Widget build(BuildContext context) => Align(alignment: Alignment.centerLeft, child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: Tok.readWidth), child: child));
}

/// U4c: what a waiting/empty/failed/saved state looks like across 03.x, import and account.
/// Static pose per state (animation is U5): waiting = magnifier, empty = confused, failed = sad, saved = happy.
enum StateKind { loading, empty, failed, success }

String statePose(StateKind k) => switch (k) {
      StateKind.loading => 'kaca_pembesar',
      StateKind.empty => 'bingung',
      StateKind.failed => 'sedih',
      StateKind.success => 'gembira',
    };

/// loading = the request is running (loop, stops when the card is replaced); the others gesture once when the card appears.
MascotState stateMascot(StateKind k) => switch (k) {
      StateKind.loading => MascotState.thinking,
      StateKind.empty => MascotState.needsEvidence,
      StateKind.failed => MascotState.error,
      StateKind.success => MascotState.success,
    };

/// Fixed 72 px mascot box (the pose never shifts the text), title, body, optional action.
/// [failed] keeps the message in a live region and offers [action] ("Coba lagi" by default).
class StateCard extends StatelessWidget {
  const StateCard({super.key, required this.kind, required this.title, this.body, this.action, this.actionLabel, this.child});
  final StateKind kind;
  final String title;
  final String? body, actionLabel;
  final VoidCallback? action;
  final Widget? child;
  @override
  Widget build(BuildContext context) {
    final failed = kind == StateKind.failed;
    return Semantics(
      liveRegion: kind != StateKind.empty,
      child: SoftCard(
        key: Key('state-${kind.name}'),
        tint: kind == StateKind.success || kind == StateKind.empty,
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(crossAxisAlignment: CrossAxisAlignment.center, children: [
            Mascot(size: 72, state: stateMascot(kind), enter: true, playOnMount: true),
            const SizedBox(width: 12),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Semantics(header: true, child: Text(title, style: ts(15, FontWeight.w700, failed ? const Color(0xFF9E2222) : Tok.ink))),
                if (body != null) Padding(padding: const EdgeInsets.only(top: 2), child: Text(body!, style: ts(13, FontWeight.w400, Tok.sub))),
                if (kind == StateKind.loading) const Padding(padding: EdgeInsets.only(top: 8), child: SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2.5, color: Tok.green))),
              ]),
            ),
          ]),
          if (child != null) ...[const SizedBox(height: 10), child!],
          if (action != null)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                style: ButtonStyle(
                  minimumSize: const WidgetStatePropertyAll(Size(48, 48)),
                  padding: const WidgetStatePropertyAll(EdgeInsets.zero), // text lines up with the card text, not indented by the button
                  foregroundColor: const WidgetStatePropertyAll(Tok.greenText),
                  textStyle: WidgetStatePropertyAll(ts(14, FontWeight.w600)),
                  side: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.focused) ? const BorderSide(color: Tok.focus, width: 2) : null),
                ),
                onPressed: action,
                child: Text(actionLabel ?? 'Coba lagi'),
              ),
            ),
        ]),
      ),
    );
  }
}

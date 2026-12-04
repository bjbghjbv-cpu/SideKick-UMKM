import 'package:material_ui/material_ui.dart';

import '../core/theme.dart';
import '../ui/mascot.dart';
import '../ui/widgets.dart';

/// Honest "not built yet" screen (no sample data).
class NotBuilt extends StatelessWidget {
  const NotBuilt({super.key, required this.title, this.subtitle, required this.message, this.withFrame = true, this.action, this.actionLabel});
  final String title, message;
  final String? subtitle, actionLabel;
  final bool withFrame;
  final VoidCallback? action;

  @override
  Widget build(BuildContext context) {
    final body = Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(Tok.s24),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 380),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            const Mascot(size: 120, idlePose: 'duduk'),
            const SizedBox(height: Tok.s16),
            Semantics(header: true, child: Text(withFrame ? 'Belum tersedia' : title, textAlign: TextAlign.center, style: ts(18, FontWeight.w700))),
            const SizedBox(height: 8),
            Text(message, textAlign: TextAlign.center, style: ts(14, FontWeight.w400, Tok.sub)),
            if (action != null) ...[const SizedBox(height: Tok.s16), PrimaryButton(actionLabel ?? 'Kembali', onPressed: action)],
          ]),
        ),
      ),
    );
    return withFrame ? ScreenFrame(title: title, subtitle: subtitle, child: body) : body;
  }
}

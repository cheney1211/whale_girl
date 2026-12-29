import 'package:material_ui/material_ui.dart';
import '../../app/launcher_theme.dart';
import 'launcher_widgets.dart';

/// 复用 WPF PluginCardLayout：320 基准宽、12 间隙、174 默认高度。
class PluginMarketGrid extends StatelessWidget {
  const PluginMarketGrid({super.key, required this.children});
  final List<Widget> children;
  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (context, box) {
        final columns = ((box.maxWidth + 12) / 332).floor().clamp(1, 100);
        final width = (box.maxWidth - (columns - 1) * 12) / columns;
        return Wrap(spacing: 12, runSpacing: 12, children: [
          for (final child in children) SizedBox(width: width, child: child),
        ]);
      });
}

class PluginMarketCard extends StatelessWidget {
  const PluginMarketCard(
      {super.key,
      required this.name,
      required this.author,
      required this.version,
      required this.description,
      required this.badge,
      required this.onOpen,
      required this.primary,
      this.activity,
      this.preview,
      this.official = false});
  final String name, author, version, description;
  final Widget badge, primary;
  final Widget? activity;
  final Widget? preview;
  final VoidCallback onOpen;
  final bool official;
  @override
  Widget build(BuildContext context) {
    final colors = LauncherTheme.of(context).colors;
    final elements = description.characters;
    final summary =
        elements.length > 30 ? '${elements.take(29)}…' : description;
    final scale = MediaQuery.textScalerOf(context).scale(11) / 11;
    return SizedBox(
        height: 174 * scale.clamp(1, 2.5),
        child: Material(
          color: Colors.transparent,
          child: InkWell(
            onTap: onOpen,
            borderRadius: BorderRadius.circular(18),
            child: LauncherCard(
                child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (preview != null)
                      Padding(
                        padding: const EdgeInsets.only(right: 10),
                        child: SizedBox(width: 48, height: 48, child: preview),
                      ),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(children: [
                            Expanded(
                                child: Tooltip(
                                    message: name,
                                    child: Text(name,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                            fontSize: 17,
                                            fontWeight: FontWeight.w600,
                                            color: colors.text)))),
                            if (official)
                              const Padding(
                                  padding: EdgeInsets.only(left: 6),
                                  child: OfficialPluginBadge()),
                          ]),
                          const SizedBox(height: 2),
                          Row(children: [
                            Expanded(
                                child: Small('$author  ·  v$version',
                                    maxLines: 1)),
                            badge
                          ]),
                        ],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                Tooltip(
                    message: description, child: Small(summary, maxLines: 2)),
                const Spacer(),
                LayoutBuilder(
                    builder: (context, box) => Row(children: [
                          if (activity != null)
                            Expanded(child: activity!)
                          else
                            const Spacer(),
                          const SizedBox(width: 6),
                          primary,
                        ])),
              ],
            )),
          ),
        ));
  }
}

class OfficialPluginBadge extends StatelessWidget {
  const OfficialPluginBadge({super.key});
  @override
  Widget build(BuildContext context) => Tooltip(
        message: '鲸鲸维护的官方插件，不代表梗 Wiki 平台出品。',
        child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
            decoration: BoxDecoration(
                color: const Color(0xff1a2a47),
                border: Border.all(color: const Color(0xff86adff)),
                borderRadius: BorderRadius.circular(5)),
            child: const Text('官方',
                style: TextStyle(color: Color(0xff86adff), fontSize: 11))),
      );
}

/// 卡片动作采用 WPF 的 11 号字、10×5 内边距，避免默认按钮撑开卡片。
class MarketAction extends StatefulWidget {
  const MarketAction(this.label,
      {super.key, this.onPressed, this.primary = false});
  final String label;
  final VoidCallback? onPressed;
  final bool primary;

  @override
  State<MarketAction> createState() => _MarketActionState();
}

class _MarketActionState extends State<MarketAction> {
  bool _hovered = false;
  bool _pressed = false;
  bool _focused = false;

  @override
  void didUpdateWidget(covariant MarketAction oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.onPressed == null && (_hovered || _pressed)) {
      _hovered = false;
      _pressed = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = LauncherTheme.of(context).colors;
    final enabled = widget.onPressed != null;
    final isDark = colors.bg.computeLuminance() < 0.5;
    final radius = BorderRadius.circular(10);
    final baseBg = widget.primary ? colors.primaryBg : colors.ghostBg;
    Color bg;
    if (!enabled) {
      bg = baseBg;
    } else if (widget.primary) {
      if (_pressed) {
        bg = Color.lerp(baseBg, Colors.black, 0.14) ?? baseBg;
      } else if (_hovered) {
        bg = baseBg.computeLuminance() > 0.85
            ? (Color.lerp(baseBg, colors.accent, 0.14) ?? baseBg)
            : (Color.lerp(baseBg, Colors.white, 0.12) ?? baseBg);
      } else {
        bg = baseBg;
      }
    } else {
      if (_pressed) {
        bg = Color.alphaBlend(
          (isDark ? Colors.white : Colors.black)
              .withValues(alpha: isDark ? 0.10 : 0.07),
          baseBg,
        );
      } else if (_hovered) {
        bg = Color.alphaBlend(
          (isDark ? Colors.white : colors.accent)
              .withValues(alpha: isDark ? 0.06 : 0.05),
          baseBg,
        );
      } else {
        bg = baseBg;
      }
    }
    final borderColor = _focused && enabled
        ? colors.accent
        : widget.primary
            ? (_hovered && enabled
                ? (baseBg.computeLuminance() > 0.6
                    ? colors.accent.withValues(alpha: 0.45)
                    : Colors.white.withValues(alpha: 0.24))
                : baseBg)
            : (_hovered && enabled
                ? (Color.lerp(colors.line, colors.accent, 0.45) ?? colors.line)
                : colors.line);
    final fg = widget.primary
        ? colors.primaryFg
        : (enabled && (_hovered || _pressed) ? colors.text : colors.text2);
    final shadows = widget.primary && enabled && !_pressed
        ? <BoxShadow>[
            BoxShadow(
              color: (isDark ? colors.accent : colors.primaryBg)
                  .withValues(alpha: _hovered ? 0.24 : 0.12),
              blurRadius: _hovered ? 10 : 4,
              offset: Offset(0, _hovered ? 2 : 1),
            ),
          ]
        : const <BoxShadow>[];

    return Opacity(
      opacity: enabled ? 1 : .43,
      child: AnimatedScale(
        scale: enabled && _pressed ? 0.97 : 1.0,
        duration: const Duration(milliseconds: 90),
        curve: Curves.easeOutCubic,
        child: Material(
          color: Colors.transparent,
          borderRadius: radius,
          child: InkWell(
            onTap: widget.onPressed,
            onHover:
                enabled ? (value) => setState(() => _hovered = value) : null,
            onHighlightChanged:
                enabled ? (value) => setState(() => _pressed = value) : null,
            onFocusChange: (value) => setState(() => _focused = value),
            borderRadius: radius,
            hoverColor: Colors.transparent,
            splashColor: Colors.transparent,
            highlightColor: Colors.transparent,
            focusColor: Colors.transparent,
            child: AnimatedContainer(
              duration: const Duration(milliseconds: 130),
              curve: Curves.easeOutCubic,
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
              decoration: BoxDecoration(
                color: bg,
                borderRadius: radius,
                border: Border.all(color: borderColor),
                boxShadow: shadows,
              ),
              child: Text(
                widget.label,
                style: TextStyle(fontSize: 11, color: fg),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

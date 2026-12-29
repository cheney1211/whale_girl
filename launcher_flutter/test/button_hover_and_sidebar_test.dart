import 'dart:io';
import 'dart:ui';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:whale_launcher/app/launcher_controller.dart';
import 'package:whale_launcher/app/launcher_theme.dart';
import 'package:whale_launcher/data/api/launcher_api.dart';
import 'package:whale_launcher/data/config/launcher_ui_config.dart';
import 'package:whale_launcher/platform/launcher_platform.dart';
import 'package:whale_launcher/ui/shell/launcher_shell.dart';
import 'package:whale_launcher/ui/tokens/launcher_tokens.dart';
import 'package:whale_launcher/ui/widgets/launcher_widgets.dart';
import 'package:whale_launcher/ui/widgets/plugin_market_layout.dart';

Widget _themed(Widget child, {LauncherColors? colors}) {
  final palette = colors ?? LauncherColors.dark();
  return LauncherTheme(
    colors: palette,
    config: const LauncherUiConfig(),
    child: MaterialApp(
      theme: buildLauncherTheme(palette),
      home: child,
    ),
  );
}

LauncherAppController _controller(Directory directory, {bool running = false}) {
  return LauncherAppController(
    platform: LauncherPlatform(directory.path,
        environment: const <String, String>{'FLUTTER_TEST': '1'}),
    api: LauncherApi(
      client: MockClient((_) async => http.Response('{"ok":false}', 200)),
      localRead: (_) async => <String, dynamic>{'ok': false},
    ),
  )..snapshot = LauncherRuntimeSnapshot(
      nodeUp: running,
      nodeReady: running,
    );
}

BoxDecoration _decorationOf(WidgetTester tester, Finder containerFinder) {
  final container = tester.widget<AnimatedContainer>(containerFinder);
  return container.decoration! as BoxDecoration;
}

void main() {
  test('全局 hoverColor 使用半透明叠层，不再覆盖不透明实心块', () {
    for (final colors in <LauncherColors>[
      LauncherColors.dark(),
      LauncherColors.light(),
    ]) {
      final theme = buildLauncherTheme(colors);
      expect(theme.hoverColor.a, lessThan(0.3));
      expect(theme.hoverColor, isNot(equals(colors.hover)));
    }
  });

  testWidgets('顶栏启动按钮悬浮柔和提亮，不会盖上灰黑色实心块', (tester) async {
    tester.view.physicalSize = const Size(1440, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final dir = Directory.systemTemp.createTempSync('whale-hover-top-');
    addTearDown(() => dir.deleteSync(recursive: true));
    final colors = LauncherColors.dark();
    final controller = _controller(dir, running: false);
    addTearDown(controller.dispose);

    await tester.pumpWidget(
      _themed(LauncherShell(controller: controller), colors: colors),
    );
    await tester.pumpAndSettle();

    final startTip = find.byTooltip('启动');
    expect(startTip, findsOneWidget);
    final inkWell = tester.widget<InkWell>(
      find.descendant(of: startTip, matching: find.byType(InkWell)),
    );
    expect(inkWell.hoverColor, Colors.transparent);

    final boxFinder =
        find.descendant(of: startTip, matching: find.byType(AnimatedContainer));
    final idleColor = _decorationOf(tester, boxFinder).color!;
    expect(idleColor, colors.accent);

    final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await mouse.addPointer(location: Offset.zero);
    addTearDown(mouse.removePointer);
    await mouse.moveTo(tester.getCenter(startTip));
    await tester.pumpAndSettle();

    final hoverDecoration = _decorationOf(tester, boxFinder);
    final hoverColor = hoverDecoration.color!;
    expect(hoverColor, isNot(equals(colors.hover)));
    expect(hoverColor.computeLuminance(),
        greaterThan(idleColor.computeLuminance()));
    expect(hoverDecoration.boxShadow, isNotEmpty);

    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('侧边栏已删除赞助入口并明确提示原作者官网', (tester) async {
    tester.view.physicalSize = const Size(1440, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final dir = Directory.systemTemp.createTempSync('whale-sidebar-links-');
    addTearDown(() => dir.deleteSync(recursive: true));
    final controller = _controller(dir);
    addTearDown(controller.dispose);

    await tester.pumpWidget(_themed(LauncherShell(controller: controller)));
    await tester.pumpAndSettle();

    expect(find.text('赞助'), findsNothing);
    expect(find.byTooltip('赞助'), findsNothing);
    expect(find.text('原作者官网/教程'), findsOneWidget);
    expect(
      find.byTooltip('打开原项目鲸鲸（Banan1cee/whale_girl）官网与使用教程'),
      findsOneWidget,
    );
    expect(find.text('检查更新'), findsOneWidget);

    // 窄窗口切换为紧凑侧栏时同样不含赞助入口且保留原作者官网提示。
    tester.view.physicalSize = const Size(940, 800);
    await tester.pumpWidget(_themed(LauncherShell(controller: controller)));
    await tester.pumpAndSettle();

    expect(find.byTooltip('赞助'), findsNothing);
    expect(find.byTooltip('原作者官网/教程（原项目）'), findsOneWidget);
    expect(find.byTooltip('检查更新'), findsOneWidget);

    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('通用按钮与插件市场按钮悬浮态有柔和变化且禁用态不响应悬浮', (tester) async {
    final colors = LauncherColors.dark();
    await tester.pumpWidget(
      _themed(
        Scaffold(
          body: Row(
            children: <Widget>[
              LauncherButton(
                '主按钮',
                kind: LauncherButtonKind.primary,
                onPressed: () {},
              ),
              const LauncherButton(
                '禁用按钮',
                kind: LauncherButtonKind.primary,
                onPressed: null,
              ),
              MarketAction(
                '安装',
                primary: true,
                onPressed: () {},
              ),
            ],
          ),
        ),
        colors: colors,
      ),
    );
    await tester.pumpAndSettle();

    final primaryBtn = find.widgetWithText(LauncherButton, '主按钮');
    final disabledBtn = find.widgetWithText(LauncherButton, '禁用按钮');
    final marketBtn = find.widgetWithText(MarketAction, '安装');

    final primaryBox = find.descendant(
        of: primaryBtn, matching: find.byType(AnimatedContainer));
    final disabledBox = find.descendant(
        of: disabledBtn, matching: find.byType(AnimatedContainer));
    final marketBox = find.descendant(
        of: marketBtn, matching: find.byType(AnimatedContainer));

    final beforePrimary = _decorationOf(tester, primaryBox).color!;
    final beforeDisabled = _decorationOf(tester, disabledBox).color!;
    final beforeMarket = _decorationOf(tester, marketBox).color!;

    final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await mouse.addPointer(location: Offset.zero);
    addTearDown(mouse.removePointer);

    await mouse.moveTo(tester.getCenter(primaryBtn));
    await tester.pumpAndSettle();
    final afterPrimary = _decorationOf(tester, primaryBox).color!;
    expect(afterPrimary, isNot(equals(beforePrimary)));
    expect(afterPrimary, isNot(equals(colors.hover)));

    await mouse.moveTo(tester.getCenter(disabledBtn));
    await tester.pumpAndSettle();
    expect(_decorationOf(tester, disabledBox).color, beforeDisabled);

    await mouse.moveTo(tester.getCenter(marketBtn));
    await tester.pumpAndSettle();
    final afterMarket = _decorationOf(tester, marketBox).color!;
    expect(afterMarket, isNot(equals(beforeMarket)));
    expect(afterMarket, isNot(equals(colors.hover)));
  });
}

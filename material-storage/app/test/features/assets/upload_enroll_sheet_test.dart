/// 入伍过渡页单测(feat/ios-bg-enqueue A4,§8.2 A-T4):全屏卡片渲染
/// 标题「正在准备上传」/提示「请勿切换至后台」/进度 N/M(D9 文件数口径)/
/// 当前文件名;入伍完成切成功态「已开始上传,现在可以后台运行啦~」停留后
/// pop(true);取消经 CancelToken 通知 run,收尾后 pop(false)。P2-4:run 抛
/// cancel 型异常 / token 已取消 → 同取消口径 pop(false) 零 toast(不再落
/// 「意外异常」静默分支)。
/// (folder_form_sheet_test 同款宿主按钮弹层模式;1.2s 成功态停留走
/// testWidgets 假时钟 pump,无真实等待。)
///
/// 类型缝注记(并行包):sheet 读 `EnrollBatchOutcome.results`,而
/// upload_enroller.dart 现为 `enrolled` —— PM 对齐后本文件构造侧字段名
/// 同步(一行)。
library;

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/transfers/upload_enroller.dart';
import 'package:ms_app/features/assets/upload_enroll_sheet.dart';

void main() {
  /// 全部成功批次结果(n 个 EnrollResult,零失败)。
  EnrollBatchOutcome fullOutcome(int n) => EnrollBatchOutcome(
    enrolled: [
      for (var i = 0; i < n; i++)
        EnrollResult(
          uploadId: 'u$i',
          bucket: 'ms-bucket',
          key: 'p/f/k$i',
          totalParts: 1,
          handles: const [],
          cancelToken: CancelToken(), // P2-6:占位(sheet 层用不到)
          totalBytesReal: 1,
        ),
    ],
    failures: const [],
  );

  /// 宿主按钮弹层(folder_form_sheet_test 同款);verdict 经 Completer 收口。
  Future<(Completer<bool?>, List<String>)> pumpHost(
    WidgetTester tester, {
    required int total,
    required Future<EnrollBatchOutcome> Function(
      EnrollProgress onProgress,
      CancelToken token,
    )
    run,
  }) async {
    final verdict = Completer<bool?>();
    final toasts = <String>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Builder(
            builder: (ctx) => Center(
              child: FilledButton(
                onPressed: () async {
                  final v = await showEnrollSheet(
                    ctx,
                    total: total,
                    run: run,
                    toast: (m) => toasts.add(m),
                  );
                  if (!verdict.isCompleted) verdict.complete(v);
                },
                child: const Text('open'),
              ),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('open'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200)); // 150ms 弹层过渡
    return (verdict, toasts);
  }

  testWidgets('A-T4: 渲染标题/提示/进度 N/M/当前文件名;完成切成功态文案后 '
      'pop(true) 且不 toast', (tester) async {
    final gate = Completer<void>();
    final (verdict, toasts) = await pumpHost(
      tester,
      total: 3,
      run: (onProgress, token) async {
        onProgress(1, 3, 'IMG_0001.jpg');
        await gate.future;
        return fullOutcome(3);
      },
    );
    expect(find.text('正在准备上传'), findsOneWidget);
    expect(find.textContaining('请勿切换至后台'), findsOneWidget);
    expect(find.text('1 / 3'), findsOneWidget, reason: 'D9:文件数 N/M');
    expect(find.text('IMG_0001.jpg'), findsOneWidget);
    expect(find.text('取消'), findsOneWidget);

    gate.complete(); // 入伍完成
    await tester.pump(); // 成功态卡片
    expect(find.text('已开始上传'), findsOneWidget);
    expect(find.textContaining('现在可以后台运行啦'), findsOneWidget);
    await tester.pump(const Duration(milliseconds: 1300)); // 1.2s 停留
    await tester.pump(const Duration(milliseconds: 200)); // 收起过渡
    expect(await verdict.future, isTrue);
    expect(toasts, isEmpty, reason: '成功路径不 toast');
    expect(find.text('正在准备上传'), findsNothing, reason: '已自动收起');
  });

  testWidgets('A-T4: 取消按钮:CancelToken 通知 run,等收尾后 pop(false)', (tester) async {
    final (verdict, toasts) = await pumpHost(
      tester,
      total: 3,
      run: (onProgress, token) async {
        onProgress(1, 3, 'a.jpg');
        await token.whenCancel; // sheet 取消即通知 enroller(D4)
        return fullOutcome(0);
      },
    );
    await tester.tap(find.text('取消'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(await verdict.future, isFalse, reason: '取消收口 false');
    expect(toasts, isEmpty, reason: '取消由调用方提示,本层不重复 toast');
    expect(find.text('正在准备上传'), findsNothing, reason: '已收起');
  });

  testWidgets('P2-4: run 抛 cancel 型 DioException → pop(false) 且不 toast '
      '(取消反馈不再落「意外异常 pop(null)」静默分支)', (tester) async {
    final (verdict, toasts) = await pumpHost(
      tester,
      total: 3,
      run: (onProgress, token) async {
        onProgress(1, 3, 'a.jpg');
        await token.whenCancel; // 用户取消 → enroller 抛取消型异常
        throw DioException(
          requestOptions: RequestOptions(),
          type: DioExceptionType.cancel,
        );
      },
    );
    await tester.tap(find.text('取消'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(await verdict.future, isFalse, reason: '取消类异常同取消口径收口 false');
    expect(toasts, isEmpty, reason: '不 toast(flow 对 false 已有「已取消上传」提示)');
    expect(find.text('正在准备上传'), findsNothing, reason: '已收起');
  });

  testWidgets('P2-4: token 已取消而 run 抛非 cancel 异常 → 同样 pop(false) 不 toast', (
    tester,
  ) async {
    final (verdict, toasts) = await pumpHost(
      tester,
      total: 3,
      run: (onProgress, token) async {
        onProgress(1, 3, 'a.jpg');
        await token.whenCancel;
        throw StateError('非取消型意外错误'); // 取消竞态下冒出的其他异常
      },
    );
    await tester.tap(find.text('取消'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(await verdict.future, isFalse, reason: 'token.isCancelled 优先归取消口径');
    expect(toasts, isEmpty, reason: '取消路径零 toast');
    expect(find.text('正在准备上传'), findsNothing, reason: '已收起');
  });
}

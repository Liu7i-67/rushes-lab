/// withTransientRetry 单测(iOS 后台上传回前台误判失败修复,2026-11-30):
/// - connectionTimeout 重试至成功(尝试计数 + 退避顺序 [1s,2s] + 注入 sleep
///   零真实等待);
/// - 耗尽后抛最后一次异常(尝试恰好 attempts 次,退避照发);
/// - connectionError 默认不重试、retryMayHaveArrived=true 时重试;
/// - badResponse 409 不重试,单次即抛(状态码分支语义不弱化);
/// - 非 DioException(UploadAmbiguousException 同款)直透,绝不重试;
/// - 退避前/退避期间 cancelToken 取消 → 立即抛取消且不再尝试。
library;

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/assets_upload_api.dart';
import 'package:ms_app/core/api/transient_retry.dart';

DioException _dio(DioExceptionType type, {Object? error}) => DioException(
      requestOptions: RequestOptions(path: '/retry'),
      type: type,
      error: error,
    );

void main() {
  /// 注入退避:记录调用序,零真实等待(本组所有用例共用)。
  final sleeps = <Duration>[];
  Future<void> fakeSleep(Duration d) async => sleeps.add(d);

  setUp(sleeps.clear);

  test('connectionTimeout 重试至成功:attempt 计数 + 退避 [1s,2s] + 零真实等待',
      () async {
    var calls = 0;
    final sw = Stopwatch()..start();
    final got = await withTransientRetry<String>(
      () async {
        calls++;
        if (calls < 3) throw _dio(DioExceptionType.connectionTimeout);
        return 'ok';
      },
      sleep: fakeSleep,
    );
    sw.stop();
    expect(got, 'ok');
    expect(calls, 3, reason: '首试失败 + 2 次重试');
    expect(sleeps, const [Duration(seconds: 1), Duration(seconds: 2)],
        reason: '退避顺序 [1s,2s]');
    expect(sw.elapsed, lessThan(const Duration(seconds: 1)),
        reason: 'sleep 注入桩,零真实等待');
  });

  test('耗尽后抛最后一次异常(尝试恰好 attempts 次)', () async {
    var calls = 0;
    await expectLater(
      withTransientRetry<String>(
        () async {
          calls++;
          throw _dio(DioExceptionType.connectionTimeout, error: 'boom-$calls');
        },
        sleep: fakeSleep,
      ),
      throwsA(isA<DioException>()
          .having((e) => e.error, 'error', 'boom-3')
          .having((e) => e.type, 'type', DioExceptionType.connectionTimeout)),
      reason: '抛最后一次(第 3 次)的异常,不是首次的',
    );
    expect(calls, 3);
    expect(sleeps, const [Duration(seconds: 1), Duration(seconds: 2)]);
  });

  test('connectionError 默认不重试(retryMayHaveArrived=false):单次即抛', () async {
    var calls = 0;
    await expectLater(
      withTransientRetry<String>(
        () async {
          calls++;
          throw _dio(DioExceptionType.connectionError, error: 'ce');
        },
        sleep: fakeSleep,
      ),
      throwsA(isA<DioException>()
          .having((e) => e.type, 'type', DioExceptionType.connectionError)),
    );
    expect(calls, 1, reason: '请求可能已达,默认语义绝不重放');
    expect(sleeps, isEmpty, reason: '不重试就不该退避');
  });

  test('connectionError 且 retryMayHaveArrived=true → 重试至成功', () async {
    var calls = 0;
    final got = await withTransientRetry<String>(
      () async {
        calls++;
        if (calls == 1) throw _dio(DioExceptionType.connectionError);
        return 'ok';
      },
      retryMayHaveArrived: true,
      sleep: fakeSleep,
    );
    expect(got, 'ok');
    expect(calls, 2);
    expect(sleeps, const [Duration(seconds: 1)]);
  });

  test('badResponse 409 不重试:单次原样上抛,不退避', () async {
    var calls = 0;
    final resp = Response<dynamic>(
      requestOptions: RequestOptions(path: '/create'),
      statusCode: 409,
      data: {'detail': '该文件夹已存在同名文件'},
    );
    await expectLater(
      withTransientRetry<String>(
        () async {
          calls++;
          throw DioException(
            requestOptions: RequestOptions(path: '/create'),
            type: DioExceptionType.badResponse,
            response: resp,
          );
        },
        retryMayHaveArrived: true, // 即便开重试开关,状态码错误也不重试
        sleep: fakeSleep,
      ),
      throwsA(isA<DioException>().having((e) => e.type, 'type',
          DioExceptionType.badResponse)),
    );
    expect(calls, 1);
    expect(sleeps, isEmpty);
  });

  test('非 DioException(UploadAmbiguousException 同款)直透,绝不重试', () async {
    var calls = 0;
    final boom = UploadAmbiguousException('complete 响应丢失');
    await expectLater(
      withTransientRetry<String>(
        () async {
          calls++;
          throw boom;
        },
        retryMayHaveArrived: true,
        sleep: fakeSleep,
      ),
      throwsA(same(boom)),
    );
    expect(calls, 1, reason: 'ambiguous 禁自动重传,重试层不得稀释');
    expect(sleeps, isEmpty);
  });

  test('退避期间 cancelToken 取消 → 立即抛取消,且不再尝试', () async {
    final token = CancelToken();
    var calls = 0;
    await expectLater(
      withTransientRetry<String>(
        () async {
          calls++;
          throw _dio(DioExceptionType.connectionTimeout);
        },
        cancelToken: token,
        sleep: (_) async {
          token.cancel('用户取消'); // 退避等待中取消(退避期间)
        },
      ),
      throwsA(isA<DioException>()
          .having((e) => e.type, 'type', DioExceptionType.cancel)),
    );
    expect(calls, 1, reason: '退避后取消即停,不再发起下一次尝试');
  });

  test('进入退避前已取消 → 立即抛取消,不 sleep 不重试', () async {
    final token = CancelToken();
    token.cancel('用户取消');
    var calls = 0;
    await expectLater(
      withTransientRetry<String>(
        () async {
          calls++;
          throw _dio(DioExceptionType.connectionTimeout);
        },
        cancelToken: token,
        sleep: fakeSleep,
      ),
      throwsA(isA<DioException>()
          .having((e) => e.type, 'type', DioExceptionType.cancel)),
    );
    expect(calls, 1);
    expect(sleeps, isEmpty, reason: '已取消连退避都不进');
  });
}

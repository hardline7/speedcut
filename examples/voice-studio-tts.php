<?php

declare(strict_types=1);

// 내 서버의 HTTPS 주소를 SPEEDCUT_PUBLIC_URL에 지정하세요.
// SPEEDCUT_TTS_API_KEY 환경 변수와 PHP cURL 확장이 필요합니다.
// php voice-studio-tts.php '읽을 문장' output.wav [목소리 ID]
// php voice-studio-tts.php --bgm '차분한 피아노와 가벼운 타악기' 30 output.wav

function serverOrigin(): string
{
    $value = trim((string) getenv('SPEEDCUT_PUBLIC_URL'));
    if (!preg_match('~^https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?$~D', $value)
        || filter_var($value, FILTER_VALIDATE_URL) === false) {
        throw new RuntimeException('SPEEDCUT_PUBLIC_URL에 내 서버의 HTTPS 주소만 입력하세요.');
    }
    return rtrim($value, '/');
}

function requestAudio(string $path, string $key, ?array $payload = null, $file = null): string
{
    if (!str_starts_with($path, '/api/')) {
        throw new RuntimeException('서버에서 반환한 API 경로를 확인하세요.');
    }
    $url = serverOrigin() . $path;
    $curl = curl_init($url);
    $headers = ['Authorization: Bearer ' . $key];
    $options = [
        CURLOPT_RETURNTRANSFER => $file === null,
        CURLOPT_CONNECTTIMEOUT => 10,
        CURLOPT_TIMEOUT => 30,
    ];
    if ($payload !== null) {
        $headers[] = 'Content-Type: application/json';
        $options[CURLOPT_POST] = true;
        $options[CURLOPT_POSTFIELDS] = json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_THROW_ON_ERROR);
    }
    $options[CURLOPT_HTTPHEADER] = $headers;
    if ($file !== null) {
        $options[CURLOPT_FILE] = $file;
        $options[CURLOPT_TIMEOUT] = 180;
    }
    curl_setopt_array($curl, $options);
    $body = curl_exec($curl);
    $status = curl_getinfo($curl, CURLINFO_RESPONSE_CODE);
    $error = curl_error($curl);
    curl_close($curl);

    if ($body === false) {
        throw new RuntimeException($error);
    }
    if ($status < 200 || $status >= 300) {
        throw new RuntimeException("SpeedCut HTTP $status" . (is_string($body) ? ": $body" : ''));
    }
    return is_string($body) ? $body : '';
}

function downloadAudio(string $path, string $key, string $output): void
{
    $temporary = tempnam(dirname($output), '.speedcut-');
    if ($temporary === false) {
        throw new RuntimeException('음성 결과를 저장할 임시 파일을 만들지 못했습니다.');
    }
    try {
        $file = fopen($temporary, 'wb');
        if ($file === false) {
            throw new RuntimeException('WAV 파일을 열지 못했습니다.');
        }
        try {
            requestAudio($path, $key, null, $file);
        } finally {
            fclose($file);
        }
        if (!rename($temporary, $output)) {
            throw new RuntimeException('WAV 파일을 저장하지 못했습니다.');
        }
    } finally {
        if (is_file($temporary)) {
            unlink($temporary);
        }
    }
}

try {
    $key = getenv('SPEEDCUT_TTS_API_KEY');
    if (!$key || empty($argv[1])) {
        throw new RuntimeException('API 키와 읽을 문장을 지정해 주세요.');
    }
    if ($argv[1] === '--bgm') {
        $path = '/api/bgm/v1/jobs';
        $duration = filter_var($argv[3] ?? '30', FILTER_VALIDATE_INT);
        if (empty($argv[2]) || $duration === false) {
            throw new RuntimeException('음악 설명과 길이(초)를 지정해 주세요.');
        }
        $input = ['prompt' => $argv[2], 'duration' => $duration];
        $output = $argv[4] ?? 'bgm.wav';
    } else {
        $path = '/api/tts/v1/jobs';
        $input = ['text' => $argv[1]];
        if (isset($argv[3])) {
            $input['voice'] = $argv[3];
        }
        $output = $argv[2] ?? 'speech.wav';
    }
    $job = json_decode(requestAudio($path, $key, $input), true, 512, JSON_THROW_ON_ERROR);
    $deadline = time() + 600;
    do {
        sleep(3);
        $status = json_decode(requestAudio($job['status_url'], $key), true, 512, JSON_THROW_ON_ERROR);
        switch ($status['status']) {
            case 'done':
                downloadAudio($status['audio_url'], $key, $output);
                fwrite(STDOUT, "$output\n");
                exit(0);
            case 'failed':
            case 'cancelled':
                throw new RuntimeException($status['error'] ?? '음성 요청이 취소됐습니다.');
        }
    } while (time() < $deadline);

    throw new RuntimeException('대기 시간을 넘겼습니다. 작업 조회 주소 ' . $job['status_url']);
} catch (Throwable $error) {
    fwrite(STDERR, $error->getMessage() . PHP_EOL);
    exit(1);
}

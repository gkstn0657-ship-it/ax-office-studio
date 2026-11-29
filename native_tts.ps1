# Fixed native Korean TTS worker. Input is UTF-8 JSON on stdin, never executable text.
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$synth = $null
$memory = $null
try {
    $request = [Console]::In.ReadToEnd() | ConvertFrom-Json
    if ($null -eq $request.text -or $request.text -isnot [string] -or $request.text.Length -lt 1 -or $request.text.Length -gt 1500) {
        throw 'Invalid text length.'
    }
    Add-Type -AssemblyName System.Speech
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $voices = @($synth.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'ko-KR' })
    if ($voices.Count -eq 0) { throw 'No enabled Korean voice.' }
    $chosen = $null
    foreach ($installed in $voices) {
        try {
            $synth.SelectVoice($installed.VoiceInfo.Name)
            $chosen = $synth.Voice
            break
        } catch { }
    }
    if ($null -eq $chosen) { throw 'Korean voice activation failed.' }
    $synth.Rate = 0
    $synth.Volume = 100
    $memory = New-Object System.IO.MemoryStream
    $synth.SetOutputToWaveStream($memory)
    $synth.Speak($request.text)
    $synth.SetOutputToNull()
    $audio = $memory.ToArray()
    if ($audio.Length -gt 6291456) { throw 'Audio exceeds output limit.' }
    $result = [pscustomobject]@{
        audio_base64 = [Convert]::ToBase64String($audio)
        voice = $chosen.Name
        language = $chosen.Culture.Name
        backend = 'Windows System.Speech'
        sample_rate = 22050
    }
    [Console]::Out.Write(($result | ConvertTo-Json -Compress))
} catch {
    # Do not return the spoken text, stdin, user paths or exception details.
    [Console]::Error.Write('Native Korean speech synthesis unavailable.')
    exit 1
} finally {
    if ($null -ne $synth) { $synth.Dispose() }
    if ($null -ne $memory) { $memory.Dispose() }
}

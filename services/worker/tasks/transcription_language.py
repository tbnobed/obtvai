"""Acoustic validation of language guesses; never assume an English library."""
import math

CONFUSABLES = {"ms", "cy", "nn", "haw", "jw", "br", "la"}


class LanguageReviewRequired(ValueError):
    def __init__(self, evidence):
        self.evidence = evidence
        super().__init__("Source language is ambiguous. Choose the source speech language and re-transcribe.")


def acoustic_score(segments):
    weighted = [(float(s.avg_logprob), max(1, len(getattr(s, "tokens", ()))))
                for s in segments if s.text.strip()
                and getattr(s, "compression_ratio", 0) < 2.4
                and math.isfinite(float(s.avg_logprob))]
    return sum(score * weight for score, weight in weighted) / sum(w for _, w in weighted) if weighted else None


def validate_language(probes, decode):
    """Probes contain speech-only samples, language guesses and probabilities.

    decode(probe, language) returns an acoustic log score, not translated text.
    Every alternative must beat the initial guess acoustically, not by a bias.
    """
    votes = {}
    for p in probes:
        votes[p["language"]] = votes.get(p["language"], 0) + p["probability"]
    if not votes:
        return None, {"status": "no_speech", "votes": {}}
    initial = max(votes, key=votes.get)
    alternatives = sorted((lang for lang in votes if lang != initial and votes[lang] >= .3),
                          key=votes.get, reverse=True)
    challenger = alternatives[0] if alternatives else ("en" if initial in CONFUSABLES else None)
    evidence = {"initial_language": initial, "votes": votes, "selected_language": initial,
                "status": "automatic", "validation": []}
    if not challenger:
        return initial, evidence
    differences = []
    for probe in probes:
        original, alternative = decode(probe, initial), decode(probe, challenger)
        if original is None or alternative is None:
            continue
        delta = alternative - original
        evidence["validation"].append({"start": probe["start"], "initial_score": original,
                                       "alternative": challenger, "alternative_score": alternative})
        differences.append(delta)
    if not differences:
        evidence["status"] = "needs_review"
        raise LanguageReviewRequired(evidence)
    mean = sum(differences) / len(differences)
    if mean >= .15 and sum(d >= .10 for d in differences) >= math.ceil(.6 * len(differences)):
        evidence.update(selected_language=challenger, status="acoustically_validated")
        return challenger, evidence
    if mean <= -.10:
        evidence["status"] = "acoustically_validated"
        return initial, evidence
    evidence["status"] = "needs_review"
    raise LanguageReviewRequired(evidence)


def detect_audio_language(model, audio_path, log):
    import json
    import subprocess
    import tempfile
    from pathlib import Path
    duration = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", audio_path],
        capture_output=True, text=True, timeout=30, check=True)
    duration = float(duration.stdout.strip())
    probes = []
    with tempfile.TemporaryDirectory(prefix="obtv-language-") as tmp:
        for i, fraction in enumerate((.1, .3, .5, .7, .9) if duration > 60 else (0.,)):
            start = duration * fraction
            path = str(Path(tmp) / f"{i}.wav")
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-t", "30", "-i", audio_path,
                 "-ar", "16000", "-ac", "1", path], capture_output=True, timeout=120, check=True)
            _, info = model.transcribe(path, beam_size=1, vad_filter=True,
                                       condition_on_previous_text=False, without_timestamps=True)
            if float(getattr(info, "duration_after_vad", 30)) < 2:
                continue
            probes.append({"start": start, "path": path, "language": info.language,
                           "probability": float(info.language_probability or 0)})
        def decode(probe, language):
            segments, _ = model.transcribe(
                probe["path"], language=language, beam_size=3, vad_filter=True,
                condition_on_previous_text=False, without_timestamps=True)
            return acoustic_score(list(segments))
        language, evidence = validate_language(probes, decode)
    log("Language evidence: " + json.dumps(evidence, sort_keys=True))
    return language, evidence

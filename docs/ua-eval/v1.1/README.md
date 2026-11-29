# v1.1.0-dev 평가 원문

- [기존 20문항](../../../model/ua_eval.json) · [새 리허설 8문항](../../../model/ua_dev_eval.json) · [집계 기준과 출처](../../ua-dev-report.md).
- 원문: [이전 유아](legacy.json), [0.6B Q4](fast.json), [0.6B Q8](balanced.json), [1.7B Q4](quality.json). 오답과 부정확한 주장이 포함돼 있습니다. 실제 시청자·디스코드 대화는 쓰지 않았습니다.
- `guarded`가 참인 문항은 정해진 문구가 반환되어 생성 시간에서 제외됐습니다. `first_ms`는 비어 있지 않은 첫 텍스트 조각, `ms`는 테스트 도구에 전체 답이 도착할 때까지입니다. 이 기록은 새 OBS 장면 전환 질문의 경계 규칙을 보강하기 전의 비교입니다.

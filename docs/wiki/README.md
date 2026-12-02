# NewAI와 Ai-project 문서실

이곳은 **저장소와 배포본에서 읽는 Wiki 문서 원본**이에요. GitHub의 별도 Wiki 탭이나 Pages에는 아직 게시하지 않았어요.

| 어디서 시작하나요? | 문서 |
| --- | --- |
| NewAI를 처음 열고 유아에게 질문하고 싶어요. | [NewAI 홈](NewAI/Home.md) → [첫 대화 퀘스트](NewAI/Quick-Start.md) |
| 유아는 그대로 두고 다른 언어 모델을 써 보고 싶어요. | [모델 교체 퀘스트](NewAI/Model-Providers.md) |
| 비공개 가상 상황에서 모델과 음성을 시험하고 싶어요. | [SMD 장면과 신호 모니터](NewAI/SMD-Scenes.md) |
| 2022년의 SMD와 지금의 장면, 기존 AI 모델이 어떻게 다른지 궁금해요. | [SMD와 모델 비교](NewAI/SMD-and-Models.md) → [원자료와 재구성](../smd-definition.md) |
| 내장 모델을 NVIDIA에서 돌리고 싶어요. | [CUDA 퀘스트](NewAI/CUDA.md) |
| 송출 없이 진행을 연습하고 싶어요. | [비공개 리허설](NewAI/Broadcast-Rehearsal.md) |
| 기존 Ai-project 콘솔에서 NewAI에 말을 걸고 싶어요. | [Ai-project 홈](Ai-project/Home.md) → [NewAI 연결 퀘스트](Ai-project/NewAI-Integration.md) |

## 문서를 유지하는 순서

- **현재 — PR에서 원본 검토:** 각 폴더의 `Home.md`와 `_Sidebar.md`가 첫 화면과 목차예요. 파일명은 고정하고, 제목은 한국어로 읽히게 써요. 한 페이지에 한 작업만 안내하고, 완료 상태와 원상 복구 방법을 둬요. 새 사용법과 과거 실측 보고서는 섞지 않아요. [에틸라 문서](https://docs.google.com/document/d/1__SYo2zSRYOYxL0Enex7gIufDeDr_59Jv-k9xp73lvg/edit?usp=sharing)는 홈에서 가지를 찾아 들어가는 구조만 참고했어요.
- **다음 — GitHub Wiki:** 두 프로젝트는 Wiki가 각각 별도예요. 각 폴더의 Markdown을 대응 Wiki의 루트에 옮기고, 같은 Wiki의 `Page.md`는 `Page`로, 다른 Wiki의 문서는 상대 프로젝트의 `/wiki/Page` 전체 주소로 바꿔요. 저장소 문서·코드는 이 버전과 일치하는 저장소의 전체 주소로 바꾸고, 이미지는 버전이 고정된 공개 이미지 주소를 쓰거나 Wiki에 함께 복사해요. 공개 전 홈·사이드바·이전/다음·문단 링크·이미지를 클릭해 확인해요. [GitHub의 Wiki 편집 안내](https://docs.github.com/en/communities/documenting-your-project-with-wikis/adding-or-editing-wiki-pages)에서 별도 `.wiki.git` 저장소와 초기 페이지 생성 방법을 볼 수 있어요.
- **나중 — GitHub Pages:** 문서가 안정되면 같은 Markdown을 정적 HTML로 변환해 GitHub Actions로 게시해요. 사이드바·문서 주소·이미지·이전 버전 링크를 먼저 정하고, 원본은 Markdown 한 곳에만 둬요. Wiki나 Pages에서 따로 본문을 고쳐 서로 달라지지 않게 해요. [GitHub의 Pages 게시 원본 안내](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site).

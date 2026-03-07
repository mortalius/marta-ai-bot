# Исследование: Charlie Mnemonic Memory System (LTM/STM/Episodic)
> Status: done (findings applied: 4-layer memory with reflection + consolidation, without embeddings/entity graph)

## Описание

Исследовать архитектуру памяти Charlie Mnemonic от GoodAI — один из немногих open-source проектов с продвинутой системой долгосрочной памяти для AI-ассистентов. Понять, что можно перенять для Marta.

## Что известно

Charlie Mnemonic (https://github.com/GoodAI/charlie-mnemonic) использует три типа памяти:

### Long-Term Memory (LTM)
- Хранение фактов, предпочтений, знаний о пользователе
- Персистентная, выживает между сессиями
- У нас аналог: таблица `user_memory` (плоский список фактов)

### Short-Term Memory (STM)
- Контекст текущего разговора
- Ограничен окном контекста LLM
- У нас аналог: context compaction в Claude Agent SDK

### Episodic Memory
- Запоминание конкретных *событий* и *эпизодов*
- "Вчера ты говорил, что устал после работы"
- "На прошлой неделе мы обсуждали переезд"
- У нас: **НЕТ** — это главный gap

## Что исследовать

1. **Архитектура хранения** — как Charlie структурирует LTM? Vector DB? Structured DB? Гибрид?
2. **Retrieval strategy** — как выбирает, какие воспоминания релевантны текущему разговору?
3. **Memory consolidation** — как "сжимает" и обобщает старые воспоминания?
4. **Episodic memory** — как хранит события? Timestamps? Embeddings? Summaries?
5. **Forgetting** — есть ли механизм "забывания" нерелевантной информации?
6. **Evaluation** — как они измеряют качество памяти?

## Зачем это Marta

Текущая система памяти Marta — плоский список фактов (`- fact\n- fact`). Проблемы:
- Нет временного контекста ("когда я это узнал?")
- Нет приоритизации (важные и мелкие факты равны)
- Нет связей между фактами
- Memory может вырасти до неуправляемых размеров
- Агент не помнит *разговоры*, только *факты*

Улучшенная память = более "человечный" ассистент = выше retention = больше готовность платить.

## Ссылки

- GitHub: https://github.com/GoodAI/charlie-mnemonic
- Блог GoodAI: https://www.goodai.com/introducing-charlie-mnemonic/
- Блог Marek Rosa: https://blog.marekrosa.org/2024/03/introducing-charlie-mnemonic-first.html

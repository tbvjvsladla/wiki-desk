"""JSON Schema 부분집합 손 검증기(런타임 의존 없음). assets/init/answers.schema.json이 쓰는 키워드만 해석한다.

지원: type·enum·required·properties·additionalProperties(false|스키마)·items·minItems·uniqueItems·minimum·maximum·pattern·allOf·if/then.
그 밖의 키워드는 조용히 넘기지 않고 스키마 오류로 던진다(검증 누락 방지). 주석성 키워드만 건너뛴다.

TS `src/schema-check.ts`의 이식.
"""
from __future__ import annotations

from jscompat import compile_js_regex, is_finite, is_integer, is_number, js_items, num_to_str, stringify
from types_ import WikiDeskError

Schema = dict[str, object]

# 검증에 영향이 없는 주석성 키워드
ANNOTATIONS = frozenset(["$schema", "$id", "title", "$comment", "description"])
# 적용 순서를 정하는 키워드(type이 먼저 실패하면 나머지는 보지 않는다)
SUPPORTED = frozenset(["type", "enum", "required", "properties", "additionalProperties",
                       "items", "minItems", "uniqueItems", "minimum", "maximum", "pattern", "allOf", "if", "then"])


def _is_object(v: object) -> bool:
    return isinstance(v, dict)


def _type_ok(v: object, type_: object) -> bool:
    if type_ == "object":
        return _is_object(v)
    if type_ == "array":
        return isinstance(v, list)
    if type_ == "string":
        return isinstance(v, str)
    if type_ == "boolean":
        return isinstance(v, bool)
    if type_ == "integer":
        return is_integer(v)
    if type_ == "number":
        return is_number(v) and is_finite(v)
    if type_ == "null":
        return v is None
    raise WikiDeskError(f"스키마 오류: 지원하지 않는 type {stringify(type_)}")


def _value_key(v: object) -> str:
    """enum·uniqueItems 비교용 값 표기(JSON 값의 구조 동일성)"""
    return stringify(v)


def _child(at: str, key: str | int) -> str:
    return f"{at}[{key}]" if isinstance(key, int) else f"{at}.{key}"


def _check(v: object, schema: Schema, at: str, errors: list[str]) -> None:
    for key, _ in js_items(schema):
        if key not in ANNOTATIONS and key not in SUPPORTED:
            raise WikiDeskError(f"스키마 오류: 지원하지 않는 키워드 {key} ({at})")
    if "then" in schema and "if" not in schema:
        raise WikiDeskError(f"스키마 오류: if 없는 then ({at})")
    if "type" in schema and not _type_ok(v, schema["type"]):
        errors.append(f"{at}: {schema['type']} 형식이어야 한다")
        return
    for key, rule in js_items(schema):
        if key == "enum":
            if not any(_value_key(x) == _value_key(v) for x in rule):
                errors.append(f"{at}: 허용 값 {_value_key(rule)} 밖이다: {_value_key(v)}")
        elif key == "required":
            if _is_object(v):
                for name in rule:
                    if name not in v:
                        errors.append(f"{at}: 필수 키 {name}가 없다")
        elif key == "properties":
            if _is_object(v):
                for name, sub in js_items(rule):
                    if name in v:
                        _check(v[name], sub, _child(at, name), errors)
        elif key == "additionalProperties":
            if _is_object(v):
                known = {name for name, _ in js_items(schema.get("properties", {}))}
                for name, item in js_items(v):
                    if name in known:
                        continue
                    if rule is False:
                        errors.append(f"{at}: 허용하지 않는 키 {name}")
                    else:
                        _check(item, rule, _child(at, name), errors)
        elif key == "items":
            if isinstance(v, list):
                for i, item in enumerate(v):
                    _check(item, rule, _child(at, i), errors)
        elif key == "minItems":
            if isinstance(v, list) and len(v) < rule:
                errors.append(f"{at}: 항목이 {num_to_str(rule)}개 이상이어야 한다")
        elif key == "uniqueItems":
            if rule is True and isinstance(v, list) and len({_value_key(x) for x in v}) != len(v):
                errors.append(f"{at}: 중복 항목이 있다")
        elif key == "minimum":
            if is_number(v) and v < rule:
                errors.append(f"{at}: {num_to_str(rule)} 이상이어야 한다")
        elif key == "maximum":
            if is_number(v) and v > rule:
                errors.append(f"{at}: {num_to_str(rule)} 이하여야 한다")
        elif key == "pattern":
            if isinstance(v, str) and compile_js_regex(rule, unicode=True).search(v) is None:
                errors.append(f"{at}: 패턴 {rule}에 맞지 않는다")
        elif key == "allOf":
            for sub in rule:
                _check(v, sub, at, errors)
        elif key == "if":
            probe: list[str] = []
            _check(v, rule, at, probe)
            if len(probe) == 0 and "then" in schema:
                _check(v, schema["then"], at, errors)
        # type(위에서 처리)·then(if가 처리)·주석성 키워드


def schema_errors(value: object, schema: Schema) -> list[str]:
    """value를 schema로 검증해 오류 목록을 돌려준다(빈 목록 = 통과). 오류 위치는 `$` 기준 경로."""
    errors: list[str] = []
    _check(value, schema, "$", errors)
    return errors

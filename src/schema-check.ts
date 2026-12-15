// JSON Schema 부분집합 손 검증기(런타임 의존 없음). assets/init/answers.schema.json이 쓰는 키워드만 해석한다.
// 지원: type·enum·required·properties·additionalProperties(false|스키마)·items·minItems·uniqueItems·minimum·maximum·pattern·allOf·if/then.
// 그 밖의 키워드는 조용히 넘기지 않고 스키마 오류로 던진다(검증 누락 방지). 주석성 키워드만 건너뛴다.

type Schema = Record<string, unknown>;

/** 검증에 영향이 없는 주석성 키워드 */
const ANNOTATIONS: ReadonlySet<string> = new Set(["$schema", "$id", "title", "$comment", "description"]);
/** 적용 순서를 정하는 키워드(type이 먼저 실패하면 나머지는 보지 않는다) */
const SUPPORTED: ReadonlySet<string> = new Set(["type", "enum", "required", "properties", "additionalProperties",
  "items", "minItems", "uniqueItems", "minimum", "maximum", "pattern", "allOf", "if", "then"]);

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

function typeOk(v: unknown, type: string): boolean {
  switch (type) {
    case "object": return isObject(v);
    case "array": return Array.isArray(v);
    case "string": return typeof v === "string";
    case "boolean": return typeof v === "boolean";
    case "integer": return Number.isInteger(v);
    case "number": return typeof v === "number" && Number.isFinite(v);
    case "null": return v === null;
    default: throw new Error(`스키마 오류: 지원하지 않는 type ${JSON.stringify(type)}`);
  }
}

/** enum·uniqueItems 비교용 값 표기(JSON 값의 구조 동일성) */
const valueKey = (v: unknown): string => JSON.stringify(v);

const child = (at: string, key: string | number): string => (typeof key === "number" ? `${at}[${key}]` : `${at}.${key}`);

function check(v: unknown, schema: Schema, at: string, errors: string[]): void {
  for (const key of Object.keys(schema)) {
    if (!ANNOTATIONS.has(key) && !SUPPORTED.has(key)) throw new Error(`스키마 오류: 지원하지 않는 키워드 ${key} (${at})`);
  }
  if ("then" in schema && !("if" in schema)) throw new Error(`스키마 오류: if 없는 then (${at})`);
  if ("type" in schema && !typeOk(v, schema["type"] as string)) {
    errors.push(`${at}: ${schema["type"] as string} 형식이어야 한다`);
    return;
  }
  for (const key of Object.keys(schema)) {
    const rule = schema[key];
    switch (key) {
      case "enum":
        if (!(rule as unknown[]).some((x) => valueKey(x) === valueKey(v))) errors.push(`${at}: 허용 값 ${valueKey(rule)} 밖이다: ${valueKey(v)}`);
        break;
      case "required":
        if (isObject(v)) for (const name of rule as string[]) if (!Object.hasOwn(v, name)) errors.push(`${at}: 필수 키 ${name}가 없다`);
        break;
      case "properties":
        if (isObject(v)) {
          for (const [name, sub] of Object.entries(rule as Record<string, Schema>)) {
            if (Object.hasOwn(v, name)) check(v[name], sub, child(at, name), errors);
          }
        }
        break;
      case "additionalProperties":
        if (isObject(v)) {
          const known = new Set(Object.keys((schema["properties"] ?? {}) as Schema));
          for (const name of Object.keys(v).filter((n) => !known.has(n))) {
            if (rule === false) errors.push(`${at}: 허용하지 않는 키 ${name}`);
            else check(v[name], rule as Schema, child(at, name), errors);
          }
        }
        break;
      case "items":
        if (Array.isArray(v)) v.forEach((item, i) => check(item, rule as Schema, child(at, i), errors));
        break;
      case "minItems":
        if (Array.isArray(v) && v.length < (rule as number)) errors.push(`${at}: 항목이 ${rule as number}개 이상이어야 한다`);
        break;
      case "uniqueItems":
        if (rule === true && Array.isArray(v) && new Set(v.map(valueKey)).size !== v.length) errors.push(`${at}: 중복 항목이 있다`);
        break;
      case "minimum":
        if (typeof v === "number" && v < (rule as number)) errors.push(`${at}: ${rule as number} 이상이어야 한다`);
        break;
      case "maximum":
        if (typeof v === "number" && v > (rule as number)) errors.push(`${at}: ${rule as number} 이하여야 한다`);
        break;
      case "pattern":
        if (typeof v === "string" && !new RegExp(rule as string, "u").test(v)) errors.push(`${at}: 패턴 ${rule as string}에 맞지 않는다`);
        break;
      case "allOf":
        for (const sub of rule as Schema[]) check(v, sub, at, errors);
        break;
      case "if": {
        const probe: string[] = [];
        check(v, rule as Schema, at, probe);
        if (probe.length === 0 && "then" in schema) check(v, schema["then"] as Schema, at, errors);
        break;
      }
      default:
        break; // type(위에서 처리)·then(if가 처리)·주석성 키워드
    }
  }
}

/** value를 schema로 검증해 오류 목록을 돌려준다(빈 목록 = 통과). 오류 위치는 `$` 기준 경로. */
export function schemaErrors(value: unknown, schema: Schema): string[] {
  const errors: string[] = [];
  check(value, schema, "$", errors);
  return errors;
}

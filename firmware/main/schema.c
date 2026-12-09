#include "schema.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static int find_spec(const arg_spec_t *specs, size_t nspecs, const char *name)
{
    for (size_t i = 0; i < nspecs; i++) {
        if (strcmp(specs[i].name, name) == 0) {
            return (int)i;
        }
    }
    return -1;
}

static bool check_one(const cJSON *item, const arg_spec_t *spec, arg_value_t *out, char *err, size_t err_len)
{
    switch (spec->type) {
    case ARG_INT: {
        if (!cJSON_IsNumber(item)) {
            snprintf(err, err_len, "'%s' must be an integer", spec->name);
            return false;
        }
        double d = cJSON_GetNumberValue(item);
        if (!isfinite(d) || d != floor(d)) {
            snprintf(err, err_len, "'%s' must be an integer", spec->name);
            return false;
        }
        if (d < spec->min || d > spec->max) {
            snprintf(err, err_len, "'%s' must be in [%ld, %ld]", spec->name, (long)spec->min, (long)spec->max);
            return false;
        }
        out->i = (int32_t)d;
        break;
    }
    case ARG_BOOL:
        if (!cJSON_IsBool(item)) {
            snprintf(err, err_len, "'%s' must be a boolean", spec->name);
            return false;
        }
        out->i = cJSON_IsTrue(item) ? 1 : 0;
        break;
    case ARG_STR: {
        if (!cJSON_IsString(item)) {
            snprintf(err, err_len, "'%s' must be a string", spec->name);
            return false;
        }
        const char *s = cJSON_GetStringValue(item);
        size_t len = strlen(s);
        if ((int32_t)len < spec->min || (int32_t)len > spec->max) {
            snprintf(err, err_len, "'%s' length must be in [%ld, %ld]", spec->name, (long)spec->min, (long)spec->max);
            return false;
        }
        out->s = s;
        out->len = len;
        break;
    }
    case ARG_ENUM: {
        if (!cJSON_IsString(item)) {
            snprintf(err, err_len, "'%s' must be a string", spec->name);
            return false;
        }
        const char *s = cJSON_GetStringValue(item);
        for (int32_t k = 0; spec->enum_values[k]; k++) {
            if (strcmp(spec->enum_values[k], s) == 0) {
                out->i = k;
                out->s = spec->enum_values[k];
                return true;
            }
        }
        snprintf(err, err_len, "'%s' has unsupported value", spec->name);
        return false;
    }
    }
    return true;
}

bool schema_validate(const cJSON *params, const arg_spec_t *specs, size_t nspecs,
                     tool_args_t *out, char *err, size_t err_len)
{
    memset(out, 0, sizeof(*out));
    if (nspecs > SCHEMA_MAX_ARGS) {
        snprintf(err, err_len, "internal: too many args in spec");
        return false;
    }
    if (params && !cJSON_IsObject(params)) {
        snprintf(err, err_len, "params must be an object");
        return false;
    }

    if (params) {
        const cJSON *item = NULL;
        cJSON_ArrayForEach(item, params) {
            int idx = find_spec(specs, nspecs, item->string);
            if (idx < 0) {
                snprintf(err, err_len, "unknown field '%.32s'", item->string);
                return false;
            }
            if (out->v[idx].present) {
                snprintf(err, err_len, "duplicate field '%s'", specs[idx].name);
                return false;
            }
            if (!check_one(item, &specs[idx], &out->v[idx], err, err_len)) {
                return false;
            }
            out->v[idx].present = true;
        }
    }

    for (size_t i = 0; i < nspecs; i++) {
        if (out->v[i].present) {
            continue;
        }
        if (specs[i].required) {
            snprintf(err, err_len, "missing required field '%s'", specs[i].name);
            return false;
        }
        out->v[i].i = specs[i].def;
        if (specs[i].type == ARG_ENUM) {
            out->v[i].s = specs[i].enum_values[specs[i].def];
        }
    }
    return true;
}

cJSON *schema_to_json(const arg_spec_t *specs, size_t nspecs)
{
    cJSON *schema = cJSON_CreateObject();
    cJSON_AddStringToObject(schema, "type", "object");
    cJSON_AddBoolToObject(schema, "additionalProperties", false);
    cJSON *props = cJSON_AddObjectToObject(schema, "properties");
    cJSON *required = cJSON_AddArrayToObject(schema, "required");

    for (size_t i = 0; i < nspecs; i++) {
        const arg_spec_t *s = &specs[i];
        cJSON *p = cJSON_AddObjectToObject(props, s->name);
        switch (s->type) {
        case ARG_INT:
            cJSON_AddStringToObject(p, "type", "integer");
            cJSON_AddNumberToObject(p, "minimum", s->min);
            cJSON_AddNumberToObject(p, "maximum", s->max);
            if (!s->required) {
                cJSON_AddNumberToObject(p, "default", s->def);
            }
            break;
        case ARG_BOOL:
            cJSON_AddStringToObject(p, "type", "boolean");
            if (!s->required) {
                cJSON_AddBoolToObject(p, "default", s->def != 0);
            }
            break;
        case ARG_STR:
            cJSON_AddStringToObject(p, "type", "string");
            cJSON_AddNumberToObject(p, "minLength", s->min);
            cJSON_AddNumberToObject(p, "maxLength", s->max);
            break;
        case ARG_ENUM: {
            cJSON_AddStringToObject(p, "type", "string");
            cJSON *e = cJSON_AddArrayToObject(p, "enum");
            for (int k = 0; s->enum_values[k]; k++) {
                cJSON_AddItemToArray(e, cJSON_CreateString(s->enum_values[k]));
            }
            if (!s->required) {
                cJSON_AddStringToObject(p, "default", s->enum_values[s->def]);
            }
            break;
        }
        }
        if (s->doc) {
            cJSON_AddStringToObject(p, "description", s->doc);
        }
        if (s->required) {
            cJSON_AddItemToArray(required, cJSON_CreateString(s->name));
        }
    }
    return schema;
}

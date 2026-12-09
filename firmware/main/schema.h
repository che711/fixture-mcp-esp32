#pragma once

#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include "cJSON.h"

#define SCHEMA_MAX_ARGS 6

typedef enum {
    ARG_INT,   /* integer in [min, max] */
    ARG_BOOL,
    ARG_STR,   /* string, length in [min, max] */
    ARG_ENUM,  /* string, one of enum_values; value = index */
} arg_type_t;

typedef struct {
    const char *name;
    arg_type_t type;
    bool required;
    int32_t min;
    int32_t max;
    const char *const *enum_values; /* NULL-terminated, ARG_ENUM only */
    int32_t def;                    /* default for optional INT/BOOL/ENUM */
    const char *doc;
} arg_spec_t;

typedef struct {
    bool present;
    int32_t i;      /* INT, BOOL (0/1), ENUM (index) */
    const char *s;  /* STR; points into the request JSON */
    size_t len;     /* STR length */
} arg_value_t;

typedef struct {
    arg_value_t v[SCHEMA_MAX_ARGS];
} tool_args_t;

/* Validates params against specs. Unknown fields, wrong types, out-of-range
 * values and missing required fields are rejected. On error writes a
 * human-readable reason into err and returns false. */
bool schema_validate(const cJSON *params, const arg_spec_t *specs, size_t nspecs,
                     tool_args_t *out, char *err, size_t err_len);

/* Describes specs as a JSON Schema object (for the describe method). */
cJSON *schema_to_json(const arg_spec_t *specs, size_t nspecs);

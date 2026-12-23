/* Copyright 2026 Iblis Lin <iblis@apache.org>
 * SPDX-License-Identifier: Apache-2.0
 *
 * The addresses of the living QObjects, kept by Qt's own hooks (measure.py, #268).
 *
 * In C, because Qt also makes QObjects on threads of its own while the main thread waits for them
 * with Python's lock in its hands (a large QPainter.fillRect does): a hook written in Python waits
 * for that lock, and both wait for ever.
 *
 * A hash table with linear probing under one mutex. 0 is a free place, 1 a deleted one.
 */
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define FREE 0
#define GONE 1

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static uintptr_t *table;
static size_t size, used, alive;        /* `used`: the places that are not FREE */

static size_t place(uintptr_t key, size_t in)
{
    return (size_t)((key >> 4) * UINT64_C(0x9E3779B97F4A7C15)) & (in - 1);
}

static void put(uintptr_t key)
{
    size_t i = place(key, size), hole = size;
    for (; table[i] != FREE; i = (i + 1) & (size - 1)) {
        if (table[i] == key)
            return;
        if (table[i] == GONE && hole == size)
            hole = i;
    }
    if (hole == size)
        used++;
    else
        i = hole;
    table[i] = key;
    alive++;
}

static void grow(void)
{
    uintptr_t *old = table;
    size_t before = size;
    size = size ? (alive * 4 > size ? size * 2 : size) : 1 << 16;
    table = calloc(size, sizeof *table);
    if (!table)
        abort();
    used = alive = 0;
    for (size_t i = 0; i < before; i++)
        if (old[i] > GONE)
            put(old[i]);
    free(old);
}

static void added(void *object)
{
    pthread_mutex_lock(&lock);
    if ((used + 1) * 2 > size)
        grow();
    put((uintptr_t)object);
    pthread_mutex_unlock(&lock);
}

static void removed(void *object)
{
    pthread_mutex_lock(&lock);
    if (size)
        for (size_t i = place((uintptr_t)object, size); table[i] != FREE; i = (i + 1) & (size - 1))
            if (table[i] == (uintptr_t)object) {
                table[i] = GONE;
                alive--;
                break;
            }
    pthread_mutex_unlock(&lock);
}

/* `hooks` is Qt's qtHookData: [3] is called for each new QObject, [4] for each destroyed one. */
void soak_start(uintptr_t *hooks)
{
    hooks[3] = (uintptr_t)added;
    hooks[4] = (uintptr_t)removed;
}

size_t soak_count(void)
{
    pthread_mutex_lock(&lock);
    size_t n = alive;
    pthread_mutex_unlock(&lock);
    return n;
}

/* Copy at most `room` addresses to `out`; returns how many. */
size_t soak_copy(uintptr_t *out, size_t room)
{
    size_t n = 0;
    pthread_mutex_lock(&lock);
    for (size_t i = 0; i < size && n < room; i++)
        if (table[i] > GONE)
            out[n++] = table[i];
    pthread_mutex_unlock(&lock);
    return n;
}

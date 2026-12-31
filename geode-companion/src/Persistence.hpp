#pragma once

#include <Geode/Geode.hpp>
#include <matjson/std.hpp>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace gdnext {

struct Attempt {
    uint32_t index = 0;
    float startPct = 0.f;
    float endPct = 0.f;
    bool completed = false;
    bool practice = false;
    bool abandoned = false;
    int64_t timeMs = 0;
};

struct LevelTelemetry {
    int64_t id = 0;
    std::string type;
    std::string name;
    uint32_t nextAttemptIndex = 1;
    uint32_t totalAttempts = 0;
    uint32_t totalCompletions = 0;
    uint32_t fullRunAttempts = 0;
    float bestPercent = 0.f;
    int64_t lastPlayedMs = 0;
    std::vector<Attempt> attempts;
};

struct TelemetryStore {
    int schemaVersion = 1;
    std::map<std::string, LevelTelemetry> levels;
};

inline int64_t readInt(matjson::Value const& json, const char* key, int64_t fallback) {
    if (json.contains(key)) {
        auto value = json[key].asInt();
        if (value) return value.unwrap();
    }
    return fallback;
}

inline double readDouble(matjson::Value const& json, const char* key, double fallback) {
    if (json.contains(key)) {
        auto value = json[key].asDouble();
        if (value) return value.unwrap();
    }
    return fallback;
}

inline bool readBool(matjson::Value const& json, const char* key, bool fallback) {
    if (json.contains(key)) {
        auto value = json[key].asBool();
        if (value) return value.unwrap();
    }
    return fallback;
}

inline std::string readString(
    matjson::Value const& json,
    const char* key,
    std::string fallback
) {
    if (json.contains(key)) {
        auto value = json[key].asString();
        if (value) return value.unwrap();
    }
    return fallback;
}

} // namespace gdnext

template <>
struct matjson::Serialize<gdnext::Attempt> {
    static geode::Result<gdnext::Attempt> fromJson(matjson::Value const& json) {
        gdnext::Attempt attempt;
        attempt.index = static_cast<uint32_t>(gdnext::readInt(json, "i", 0));
        attempt.startPct = static_cast<float>(gdnext::readDouble(json, "s", 0.0));
        attempt.endPct = static_cast<float>(gdnext::readDouble(json, "d", 0.0));
        attempt.completed = gdnext::readBool(json, "c", false);
        attempt.practice = gdnext::readBool(json, "p", false);
        attempt.abandoned = gdnext::readBool(json, "ab", false);
        attempt.timeMs = gdnext::readInt(json, "t", 0);
        return geode::Ok(attempt);
    }

    static matjson::Value toJson(gdnext::Attempt const& attempt) {
        return matjson::makeObject({
            {"i", static_cast<int64_t>(attempt.index)},
            {"s", attempt.startPct},
            {"d", attempt.endPct},
            {"c", attempt.completed},
            {"p", attempt.practice},
            {"ab", attempt.abandoned},
            {"t", attempt.timeMs},
        });
    }
};

template <>
struct matjson::Serialize<gdnext::LevelTelemetry> {
    static geode::Result<gdnext::LevelTelemetry> fromJson(matjson::Value const& json) {
        gdnext::LevelTelemetry level;
        level.id = gdnext::readInt(json, "id", 0);
        level.type = gdnext::readString(json, "type", "");
        level.name = gdnext::readString(json, "name", "");
        level.nextAttemptIndex = static_cast<uint32_t>(gdnext::readInt(json, "nai", 1));
        level.totalAttempts = static_cast<uint32_t>(gdnext::readInt(json, "tot", 0));
        level.totalCompletions = static_cast<uint32_t>(gdnext::readInt(json, "comp", 0));
        level.fullRunAttempts = static_cast<uint32_t>(gdnext::readInt(json, "full", 0));
        level.bestPercent = static_cast<float>(gdnext::readDouble(json, "best", 0.0));
        level.lastPlayedMs = gdnext::readInt(json, "lp", 0);
        if (json.contains("att")) {
            auto attempts = json["att"].as<std::vector<gdnext::Attempt>>();
            if (attempts) level.attempts = attempts.unwrap();
        }
        return geode::Ok(level);
    }

    static matjson::Value toJson(gdnext::LevelTelemetry const& level) {
        auto json = matjson::makeObject({
            {"id", level.id},
            {"type", level.type},
            {"name", level.name},
            {"nai", static_cast<int64_t>(level.nextAttemptIndex)},
            {"tot", static_cast<int64_t>(level.totalAttempts)},
            {"comp", static_cast<int64_t>(level.totalCompletions)},
            {"full", static_cast<int64_t>(level.fullRunAttempts)},
            {"best", level.bestPercent},
            {"lp", level.lastPlayedMs},
        });
        json["att"] = level.attempts;
        return json;
    }
};

template <>
struct matjson::Serialize<gdnext::TelemetryStore> {
    static geode::Result<gdnext::TelemetryStore> fromJson(matjson::Value const& json) {
        gdnext::TelemetryStore store;
        store.schemaVersion = static_cast<int>(gdnext::readInt(json, "v", 1));
        if (json.contains("levels")) {
            auto levels = json["levels"].as<std::map<std::string, gdnext::LevelTelemetry>>();
            if (levels) store.levels = levels.unwrap();
        }
        return geode::Ok(store);
    }

    static matjson::Value toJson(gdnext::TelemetryStore const& store) {
        auto json = matjson::makeObject({
            {"v", static_cast<int64_t>(store.schemaVersion)},
        });
        json["levels"] = store.levels;
        return json;
    }
};

#include <Geode/Geode.hpp>
#include <Geode/modify/PlayLayer.hpp>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <string>
#include "Persistence.hpp"

using namespace geode::prelude;

namespace {

constexpr size_t MAX_RETAINED_ATTEMPTS = 500;

int64_t nowMilliseconds() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()
    ).count();
}

float clampPercent(float value) {
    if (!std::isfinite(value)) return 0.f;
    return std::clamp(value, 0.f, 100.f);
}

std::string levelKeyFor(GJGameLevel* level) {
    const auto id = static_cast<int64_t>(level->m_levelID.value());
    switch (level->m_levelType) {
        case GJLevelType::Main:
            return fmt::format("main:{}", id);
        case GJLevelType::Saved:
            return fmt::format("online:{}", id);
        default: {
            if (id > 0) return fmt::format("local:{}", id);
            const std::string name = level->m_levelName;
            const auto hash = std::hash<std::string>{}(name);
            return fmt::format("local:h{}", hash);
        }
    }
}

class TelemetryRecorder {
public:
    static TelemetryRecorder& get() {
        static TelemetryRecorder instance;
        return instance;
    }

    bool beginLevel(GJGameLevel* level) {
        m_sessionEnabled = Mod::get()->getSettingValue<bool>("enable-telemetry");
        m_levelKey.clear();
        if (!m_sessionEnabled || !level) return false;

        load();
        m_levelKey = levelKeyFor(level);
        auto& stats = m_store.levels[m_levelKey];
        stats.id = static_cast<int64_t>(level->m_levelID.value());
        stats.type = m_levelKey.substr(0, m_levelKey.find(':'));
        if (!level->m_levelName.empty()) stats.name = level->m_levelName;
        return true;
    }

    bool sessionEnabled() const {
        return m_sessionEnabled
            && Mod::get()->getSettingValue<bool>("enable-telemetry");
    }

    bool shouldRecordCurrentMode(bool practice) const {
        return !practice || Mod::get()->getSettingValue<bool>("include-practice-mode");
    }

    void record(
        float startPercent,
        float endPercent,
        bool completed,
        bool abandoned,
        bool practice
    ) {
        if (!sessionEnabled() || m_levelKey.empty() || !shouldRecordCurrentMode(practice)) {
            return;
        }

        auto found = m_store.levels.find(m_levelKey);
        if (found == m_store.levels.end()) return;
        auto& stats = found->second;

        gdnext::Attempt attempt;
        attempt.index = stats.nextAttemptIndex++;
        attempt.startPct = clampPercent(startPercent);
        attempt.endPct = completed ? 100.f : clampPercent(endPercent);
        attempt.completed = completed;
        attempt.abandoned = abandoned;
        attempt.practice = practice;
        attempt.timeMs = nowMilliseconds();

        stats.totalAttempts++;
        if (completed) stats.totalCompletions++;
        if (attempt.startPct <= 0.5f) stats.fullRunAttempts++;
        stats.bestPercent = std::max(stats.bestPercent, attempt.endPct);
        stats.lastPlayedMs = attempt.timeMs;
        stats.attempts.push_back(attempt);

        if (stats.attempts.size() > MAX_RETAINED_ATTEMPTS) {
            stats.attempts.erase(
                stats.attempts.begin(),
                stats.attempts.begin() + (stats.attempts.size() - MAX_RETAINED_ATTEMPTS)
            );
        }

        flush();
    }

    void flush() {
        if (!m_loaded || !m_sessionEnabled) return;
        Mod::get()->setSavedValue<gdnext::TelemetryStore>("stats", m_store);
        auto result = Mod::get()->saveData();
        if (!result) {
            log::warn("[gdnext-telemetry] Could not persist local attempt history: {}", result.unwrapErr());
        }
    }

    std::string const& activeLevelKey() const {
        return m_levelKey;
    }

private:
    void load() {
        if (m_loaded) return;
        m_store = Mod::get()->getSavedValue<gdnext::TelemetryStore>(
            "stats",
            gdnext::TelemetryStore{}
        );
        m_loaded = true;
        log::info(
            "[gdnext-telemetry] Attempt telemetry is enabled. Data is stored in this mod's Geode save file."
        );
    }

    gdnext::TelemetryStore m_store;
    std::string m_levelKey;
    bool m_loaded = false;
    bool m_sessionEnabled = false;
};

} // namespace

class $modify(GDNextTelemetryPlayLayer, PlayLayer) {
    struct Fields {
        float startPercent = -1.f;
        float maxPercent = 0.f;
        bool runOpen = false;
        bool classicLevel = true;
    };

#if GEODE_COMP_GD_VERSION >= 22090
    bool init(GJGameLevel* level, bool dontCreateObjects) {
        if (!PlayLayer::init(level, dontCreateObjects)) return false;
#else
    bool init(GJGameLevel* level, bool useReplay, bool dontCreateObjects) {
        if (!PlayLayer::init(level, useReplay, dontCreateObjects)) return false;
#endif
        auto& recorder = TelemetryRecorder::get();
        auto fields = m_fields.self();
        fields->classicLevel = !this->m_isPlatformer;
        fields->runOpen = fields->classicLevel && recorder.beginLevel(level);
        fields->startPercent = -1.f;
        fields->maxPercent = 0.f;
        return true;
    }

    float gdnextCurrentPercent() {
        float percent = this->getCurrentPercent();
        if (percent <= 0.f && this->m_player1 && this->m_levelLength > 0.f) {
            percent = this->m_player1->getPositionX() / this->m_levelLength * 100.f;
        }
        return clampPercent(percent);
    }

    void postUpdate(float dt) {
        PlayLayer::postUpdate(dt);
        auto fields = m_fields.self();
        if (!fields->runOpen || !fields->classicLevel) return;
        if (!TelemetryRecorder::get().sessionEnabled()) return;

        const float percent = gdnextCurrentPercent();
        if (fields->startPercent < 0.f) fields->startPercent = percent;
        fields->maxPercent = std::max(fields->maxPercent, percent);
    }

    void destroyPlayer(PlayerObject* player, GameObject* object) {
        auto fields = m_fields.self();
        const float deathPercent = std::max(fields->maxPercent, gdnextCurrentPercent());
        const bool antiCheat = this->m_anticheatSpike != nullptr
            && object == this->m_anticheatSpike;
        const bool legitimateDeath = !this->m_disablePlayerHitbox
            && !this->m_isTestMode
            && !antiCheat;

        PlayLayer::destroyPlayer(player, object);

        if (!fields->runOpen || !legitimateDeath) return;
        if (fields->startPercent >= 0.f) {
            TelemetryRecorder::get().record(
                fields->startPercent,
                deathPercent,
                false,
                false,
                this->m_isPracticeMode
            );
        }
        fields->runOpen = false;
    }

    void levelComplete() {
        auto fields = m_fields.self();
        if (fields->runOpen && fields->startPercent >= 0.f) {
            TelemetryRecorder::get().record(
                fields->startPercent,
                100.f,
                true,
                false,
                this->m_isPracticeMode
            );
        }
        fields->runOpen = false;
        PlayLayer::levelComplete();
    }

    void resetLevel() {
        auto fields = m_fields.self();
        const float furthest = std::max(fields->maxPercent, gdnextCurrentPercent());
        const bool wasOpen = fields->runOpen;
        const float start = fields->startPercent < 0.f ? 0.f : fields->startPercent;
        const bool practice = this->m_isPracticeMode;

        PlayLayer::resetLevel();

        if (wasOpen && furthest > start + 0.5f) {
            TelemetryRecorder::get().record(
                start,
                furthest,
                false,
                true,
                practice
            );
        }

        fields->runOpen = TelemetryRecorder::get().sessionEnabled()
            && fields->classicLevel;
        fields->startPercent = -1.f;
        fields->maxPercent = 0.f;
    }

    void onExit() {
        auto fields = m_fields.self();
        if (fields->runOpen && fields->startPercent >= 0.f) {
            const float furthest = std::max(fields->maxPercent, gdnextCurrentPercent());
            if (furthest > fields->startPercent + 0.5f) {
                TelemetryRecorder::get().record(
                    fields->startPercent,
                    furthest,
                    false,
                    true,
                    this->m_isPracticeMode
                );
            }
        }
        fields->runOpen = false;
        TelemetryRecorder::get().flush();
        PlayLayer::onExit();
    }
};

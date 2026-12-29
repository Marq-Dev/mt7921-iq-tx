// SPDX-License-Identifier: MIT
// Copyright (c) 2026 the mt7921-iq-tx contributors
//
// SoapySDR driver, transmit only: passes a program's I/Q samples on to `mt7921tx serve`, which holds the adapter, the
// channel, the largest strength, the time limit and the practice run. The few lines of text between the two are
// described in src/mt7921tx/server.py.
#include <SoapySDR/Device.hpp>
#include <SoapySDR/Errors.hpp>
#include <SoapySDR/Formats.hpp>
#include <SoapySDR/Logger.hpp>
#include <SoapySDR/Registry.hpp>

#include <arpa/inet.h>
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <fcntl.h>
#include <poll.h>
#include <stdexcept>
#include <sys/socket.h>
#include <unistd.h>

namespace {

const char *PORT = "7921";

// A program that has gone away is an error code here, not a signal that ends the radio program
#ifdef MSG_NOSIGNAL
const int QUIETLY = MSG_NOSIGNAL;
#else
const int QUIETLY = 0;
#endif

int reach(const std::string &port)
{
    const int s = socket(AF_INET, SOCK_STREAM, 0);
    sockaddr_in to{};
    to.sin_family = AF_INET;
    to.sin_port = htons(static_cast<uint16_t>(std::stoi(port)));
    to.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (s < 0)
        return -1;
#ifdef SO_NOSIGPIPE
    const int on = 1;
    setsockopt(s, SOL_SOCKET, SO_NOSIGPIPE, &on, sizeof on);
#endif
    if (connect(s, reinterpret_cast<sockaddr *>(&to), sizeof to)) {
        close(s);
        return -1;
    }
    return s;
}

// A line of the other side, empty if none comes in time.
std::string hear(int s, int ms)
{
    std::string out;
    char c;
    pollfd p{s, POLLIN, 0};
    while (out.size() < 300 && poll(&p, 1, ms) > 0 && recv(s, &c, 1, 0) == 1 && c != '\n')
        out += c;
    return out;
}

std::string ask(int s, const std::string &line, int ms)
{
    return send(s, line.data(), line.size(), QUIETLY) == static_cast<ssize_t>(line.size()) ? hear(s, ms) : "";
}

std::string value(const std::string &line, const std::string &name)
{
    const size_t a = line.find(" " + name + "=");
    if (a == std::string::npos)
        return "";
    const size_t b = a + name.size() + 2;
    return line.substr(b, line.find(' ', b) - b);
}

std::string about(const std::string &port)
{
    const int s = reach(port);
    if (s < 0)
        return "";
    const std::string said = ask(s, "about\n", 2000);
    close(s);
    return said.rfind("ok", 0) ? "" : said;
}

std::string port_of(const SoapySDR::Kwargs &args)
{
    const auto at = args.find("port");
    return at == args.end() ? PORT : at->second;
}

class Adapter : public SoapySDR::Device {
    std::string port, kind = "cf32";
    double middle, hz, rate = 2e6, gain = 0;
    int link = -1;
    size_t size = 8;
    bool over = false;
    std::string rest;                                // of a value that didn't fit whole

    static void only(int direction, size_t channel)
    {
        if (direction != SOAPY_SDR_TX || channel)
            throw std::runtime_error("mt7921au: one transmit channel, nothing else");
    }

    void idle(const char *what) const
    {
        if (link >= 0)
            throw std::runtime_error(std::string("mt7921au: ") + what + " can't change while it sends");
    }

    void ended(int ms)
    {
        const std::string said = hear(link, ms);
        over = true;
        SoapySDR::log(said.rfind("error", 0) ? SOAPY_SDR_INFO : SOAPY_SDR_ERROR, "mt7921au: " + (said.empty() ? "no report" : said));
    }

public:
    explicit Adapter(const SoapySDR::Kwargs &args) : port(port_of(args))
    {
        const std::string said = about(port);
        if (said.empty())
            throw std::runtime_error("mt7921au: start 'mt7921tx serve --port " + port + "' first");
        middle = hz = std::stod(value(said, "mhz")) * 1e6;
    }

    ~Adapter() override { shut(); }

    void shut()
    {
        if (link >= 0)
            close(link);
        link = -1;
        rest.clear();
    }

    std::string getDriverKey() const override { return "mt7921au"; }
    std::string getHardwareKey() const override { return "MT7921AU"; }
    size_t getNumChannels(const int direction) const override { return direction == SOAPY_SDR_TX; }
    bool getFullDuplex(const int, const size_t) const override { return false; }
    std::vector<std::string> listAntennas(const int direction, const size_t) const override
    {
        return direction == SOAPY_SDR_TX ? std::vector<std::string>{"TX"} : std::vector<std::string>{};
    }
    std::string getAntenna(const int, const size_t) const override { return "TX"; }
    void setAntenna(const int direction, const size_t channel, const std::string &) override { only(direction, channel); }

    // Gain: 0 dB is the strength given to `mt7921tx serve`. Less is possible, more is not.
    std::vector<std::string> listGains(const int direction, const size_t) const override
    {
        return direction == SOAPY_SDR_TX ? std::vector<std::string>{"LEVEL"} : std::vector<std::string>{};
    }
    SoapySDR::Range getGainRange(const int, const size_t, const std::string &) const override { return {-40, 0}; }
    SoapySDR::Range getGainRange(const int, const size_t) const override { return {-40, 0}; }
    void setGain(const int direction, const size_t channel, const double value) override
    {
        only(direction, channel);
        idle("the gain");
        gain = std::min(0., std::max(-40., value));
    }
    void setGain(const int direction, const size_t channel, const std::string &, const double value) override { setGain(direction, channel, value); }
    double getGain(const int, const size_t) const override { return gain; }
    double getGain(const int, const size_t, const std::string &) const override { return gain; }

    std::vector<std::string> listFrequencies(const int direction, const size_t) const override
    {
        return direction == SOAPY_SDR_TX ? std::vector<std::string>{"RF"} : std::vector<std::string>{};
    }
    SoapySDR::RangeList getFrequencyRange(const int, const size_t) const override { return {{middle - 2.9e6, middle + 2.9e6}}; }
    SoapySDR::RangeList getFrequencyRange(const int d, const size_t c, const std::string &) const override { return getFrequencyRange(d, c); }
    void setFrequency(const int direction, const size_t channel, const double f, const SoapySDR::Kwargs &) override
    {
        only(direction, channel);
        idle("the frequency");
        if (f < middle - 2.9e6 || f > middle + 2.9e6)
            throw std::runtime_error("mt7921au: only within 2.9 MHz of " + std::to_string(middle / 1e6) + " MHz, the channel that 'mt7921tx serve' was started with");
        hz = f;
    }
    void setFrequency(const int d, const size_t c, const std::string &, const double f, const SoapySDR::Kwargs &a) override { setFrequency(d, c, f, a); }
    double getFrequency(const int, const size_t) const override { return hz; }
    double getFrequency(const int, const size_t, const std::string &) const override { return hz; }

    void setSampleRate(const int direction, const size_t channel, const double r) override
    {
        only(direction, channel);
        idle("the rate");
        if (!(r >= 1000 && r <= 6e6))
            throw std::runtime_error("mt7921au: 1,000 to 6 million values per second");
        rate = r;
    }
    double getSampleRate(const int, const size_t) const override { return rate; }
    SoapySDR::RangeList getSampleRateRange(const int, const size_t) const override { return {{1000, 6e6}}; }
    std::vector<double> listSampleRates(const int, const size_t) const override { return {250e3, 1e6, 2e6, 4e6, 5e6}; }

    std::vector<std::string> getStreamFormats(const int, const size_t) const override { return {SOAPY_SDR_CF32, SOAPY_SDR_CS16, SOAPY_SDR_CS8}; }
    std::string getNativeStreamFormat(const int, const size_t, double &full) const override
    {
        full = 1;
        return SOAPY_SDR_CF32;
    }

    SoapySDR::Stream *setupStream(const int direction, const std::string &format, const std::vector<size_t> &channels, const SoapySDR::Kwargs &) override
    {
        only(direction, channels.empty() ? 0 : channels[0]);
        if (channels.size() > 1)
            throw std::runtime_error("mt7921au: one channel");
        kind = format == SOAPY_SDR_CF32 ? "cf32" : format == SOAPY_SDR_CS16 ? "cs16" : format == SOAPY_SDR_CS8 ? "cs8" : "";
        if (kind.empty())
            throw std::runtime_error("mt7921au: CF32, CS16 or CS8");
        size = SoapySDR::formatToSize(format);
        return reinterpret_cast<SoapySDR::Stream *>(this);
    }
    void closeStream(SoapySDR::Stream *) override { shut(); }
    size_t getStreamMTU(SoapySDR::Stream *) const override { return 8192; }

    int activateStream(SoapySDR::Stream *, const int flags, const long long, const size_t) override
    {
        if (flags)
            return SOAPY_SDR_NOT_SUPPORTED;
        if (link >= 0)
            return 0;
        char line[200];
        std::snprintf(line, sizeof line, "send rate=%.9g hz=%.12g gain=%.9g kind=%s\n", rate, hz, gain, kind.c_str());
        link = reach(port);
        const std::string said = link < 0 ? "nobody waits at port " + port : ask(link, line, 5000);
        if (said != "ok") {
            shut();
            throw std::runtime_error("mt7921au: " + (said.empty() ? "no answer" : said));
        }
        fcntl(link, F_SETFL, O_NONBLOCK);
        over = false;
        return 0;
    }

    // Takes what fits. That is nothing until the practice run is over and the store has room.
    int writeStream(SoapySDR::Stream *, const void *const *buffs, const size_t count, int &, const long long, const long timeoutUs) override
    {
        if (link < 0)
            return SOAPY_SDR_STREAM_ERROR;
        if (over)                                    // GNU Radio tries again after an error code, forever
            throw std::runtime_error("mt7921au: the transmission is over");
        const auto end = std::chrono::steady_clock::now() + std::chrono::microseconds(timeoutUs);
        const char *data = static_cast<const char *>(buffs[0]);
        size_t taken = 0;
        while (taken < count) {
            const auto left = std::chrono::duration_cast<std::chrono::milliseconds>(end - std::chrono::steady_clock::now()).count();
            pollfd p{link, POLLOUT | POLLIN, 0};
            if (poll(&p, 1, static_cast<int>(std::max<long long>(0, left))) <= 0)
                break;
            if (p.revents & (POLLIN | POLLHUP | POLLERR)) {
                ended(100);
                return taken ? static_cast<int>(taken) : SOAPY_SDR_STREAM_ERROR;
            }
            if (!rest.empty()) {
                const ssize_t n = send(link, rest.data(), rest.size(), QUIETLY);
                if (n > 0)
                    rest.erase(0, static_cast<size_t>(n));
                continue;
            }
            const ssize_t n = send(link, data + taken * size, (count - taken) * size, QUIETLY);
            if (n < 0) {
                if (errno == EAGAIN || errno == EINTR)
                    continue;
                ended(100);
                return SOAPY_SDR_STREAM_ERROR;
            }
            const size_t whole = (static_cast<size_t>(n) + size - 1) / size;
            rest.assign(data + taken * size + n, whole * size - static_cast<size_t>(n));
            taken += whole;
        }
        return taken || !count ? static_cast<int>(taken) : SOAPY_SDR_TIMEOUT;
    }

    // The end of the signal: waits until everything is sent, and says how it went.
    int deactivateStream(SoapySDR::Stream *, const int, const long long) override
    {
        if (link >= 0 && !over) {
            fcntl(link, F_SETFL, 0);
            if (!rest.empty())
                send(link, rest.data(), rest.size(), QUIETLY);
            shutdown(link, SHUT_WR);
            ended(90000);
        }
        shut();
        return 0;
    }

    int readStreamStatus(SoapySDR::Stream *, size_t &, int &, long long &, const long timeoutUs) override
    {
        usleep(static_cast<useconds_t>(std::min(std::max(timeoutUs, 0L), 100000L)));
        return SOAPY_SDR_TIMEOUT;
    }
};

SoapySDR::KwargsList find(const SoapySDR::Kwargs &args)
{
    const std::string port = port_of(args), said = about(port);
    if (said.empty())
        return {};
    return {{{"driver", "mt7921au"}, {"port", port}, {"label", "MT7921AU transmitter at " + value(said, "mhz") + " MHz" + (value(said, "dry") == "1" ? " (transmitter off)" : "")}}};
}

SoapySDR::Device *make(const SoapySDR::Kwargs &args) { return new Adapter(args); }

SoapySDR::Registry entry("mt7921au", &find, &make, SOAPY_SDR_ABI_VERSION);

}

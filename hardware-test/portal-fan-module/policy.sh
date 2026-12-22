# Community RP5 curve: https://github.com/Luxvao/rp5-fan-control/blob/mainline/daemon.sh
# Inputs are CPU/GPU millidegrees Celsius and Android thermal status.
fan_target() {
    local cpu=$1 gpu=$2 severity=$3 gpu_adjusted
    # Give the Portal's GPU an 8 C head start because it heated faster than the CPU sensor.
    gpu_adjusted=$((gpu + 8000))
    if [ "$severity" -ge 2 ] || [ "$gpu_adjusted" -ge 75000 ] || [ "$cpu" -ge 75000 ]; then echo 99
    elif [ "$gpu_adjusted" -ge 70000 ] || [ "$cpu" -ge 70000 ]; then echo 78
    elif [ "$gpu_adjusted" -ge 68000 ] || [ "$cpu" -ge 68000 ]; then echo 50
    elif [ "$gpu_adjusted" -ge 63000 ] || [ "$cpu" -ge 63000 ]; then echo 31
    else echo 0
    fi
}

# Increase immediately. Decrease after four cool samples below a 2 C margin.
fan_step() {
    local cpu=$1 gpu=$2 severity=$3 requested
    requested=$(fan_target "$cpu" "$gpu" "$severity")
    if [ "$requested" -ge "$duty" ]; then
        duty=$requested
        cool_samples=0
    elif [ "$(fan_target "$((cpu + 2000))" "$((gpu + 2000))" "$severity")" -lt "$duty" ]; then
        cool_samples=$((cool_samples + 1))
        if [ "$cool_samples" -ge 4 ]; then
            case "$duty" in
                99) duty=78 ;;
                78) duty=50 ;;
                50) duty=31 ;;
                *) duty=0 ;;
            esac
            cool_samples=0
        fi
    else
        cool_samples=0
    fi
}

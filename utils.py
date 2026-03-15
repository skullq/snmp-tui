def format_bps(bps: float) -> str:
    """초당 비트 수(bps)를 사람이 읽기 쉬운 단위로 변환합니다."""
    if bps >= 1_000_000_000_000:
        return f"{bps / 1_000_000_000_000:.1f} Tbps"
    elif bps >= 1_000_000_000:
        return f"{bps / 1_000_000_000:.1f} Gbps"
    elif bps >= 1_000_000:
        return f"{bps / 1_000_000:.1f} Mbps"
    elif bps >= 1_000:
        return f"{bps / 1_000:.1f} Kbps"
    return f"{bps:.1f} bps"

def calculate_bps(prev_octets: int, curr_octets: int, prev_time: float, curr_time: float) -> float:
    """수집된 Octet Delta 값을 기반으로 정확한 bps를 도출합니다."""
    if curr_time <= prev_time:
        return 0.0
    
    delta = curr_octets - prev_octets
    # Handle counter wrap-around or device reboot (negative delta)
    if delta < 0:
        delta = 0
        
    return (delta * 8) / (curr_time - prev_time)
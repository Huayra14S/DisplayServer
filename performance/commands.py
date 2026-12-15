COMMANDS = {

    "linux": {

        "cpu":
        "top -bn1 | grep Cpu",

        "ram":
        "free -h",

        "temp":
        "sensors"

    },

    "freebsd": {

        "cpu":
        "top -b -n 1",

        "ram":
        "sysctl hw.physmem",

        "temp":
        "sysctl dev.cpu | grep temperature"

    },

    "windows": {

        "cpu":
        "powershell -NoProfile -Command \"(Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average\"",

        "ram":
        "powershell -NoProfile -Command \"$os=Get-CimInstance Win32_OperatingSystem; Write-Output ('Total: ' + [math]::Round($os.TotalVisibleMemorySize/1MB,2) + ' GB'); Write-Output ('Free: ' + [math]::Round($os.FreePhysicalMemory/1MB,2) + ' GB')\"",

        "temp":
        "powershell -NoProfile -Command \"Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature | ForEach-Object { [math]::Round(($_.CurrentTemperature / 10) - 273.15,1) }\""

    }

}
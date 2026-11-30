import click


@click.command()
@click.argument("video", type=click.Path(exists=True))
@click.option("--quality", type=click.Choice(["low", "medium", "high"]), default="medium")
@click.option("--fps", type=int, default=30, help="Frames per second")
@click.option("--mute", is_flag=True, help="Remove audio")
def compress(video, quality, fps, mute):
    import subprocess
    subprocess.run(["ffmpeg", "-i", video, "-r", str(fps), "out.mp4"])


if __name__ == "__main__":
    compress()

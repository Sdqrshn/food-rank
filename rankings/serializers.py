from urllib.parse import quote
from rest_framework import serializers
from .models import Category, Dish, RankHistory, ToEatItem

class CategorySerializer(serializers.ModelSerializer):
    dish_count = serializers.SerializerMethodField()
    top_dish = serializers.SerializerMethodField()
    top_photo = serializers.SerializerMethodField()
    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = Category
        fields = ["id", "name", "category_name", "position", "dish_count", "top_dish", "top_photo", "is_uncategorized"]

    def get_dish_count(self, obj):
        return obj.dishes.count()

    def get_top_dish(self, obj):
        dish = obj.dishes.first()
        return dish.restaurant if dish else None

    def get_top_photo(self, obj):
        dish = obj.dishes.exclude(photo="").exclude(photo__isnull=True).first()
        if dish:
            request = self.context.get("request")
            return request.build_absolute_uri(dish.photo.url) if request else dish.photo.url
        return None

    def validate(self, attrs):
        attrs.pop("is_uncategorized", None)
        return attrs

    def validate_name(self, value):
        value = value.strip()
        if self.instance and self.instance.is_uncategorized:
            if value != self.instance.name:
                raise serializers.ValidationError("Uncategorized can't be renamed.")
            return value
        if value.lower() == "uncategorized":
            raise serializers.ValidationError("That name is reserved.")
        clash = Category.objects.filter(owner=self.context["request"].user, name__iexact=value)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("That category already exists.")
        return value

class RankHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = RankHistory
        fields = ["rank", "recorded_at"]


class DishSerializer(serializers.ModelSerializer):
    history = RankHistorySerializer(many=True, read_only=True)
    rank = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    is_uncategorized = serializers.BooleanField(source="category.is_uncategorized", read_only=True)

    class Meta:
        model = Dish
        fields = ["id", "category", "name", "restaurant", "price", "note",
                  "date_tried", "map_link", "photo", "elo", "created_at",
                  "rank", "total", "history", "place_id", "is_uncategorized"]
        read_only_fields = ["elo", "created_at"]

    def get_rank(self, obj):
        ids = list(obj.category.dishes.values_list("id", flat=True))
        return ids.index(obj.id) + 1

    def get_total(self, obj):
        return obj.category.dishes.count()

    def validate_category(self, value):
        if value.owner_id != self.context["request"].user.id:
            raise serializers.ValidationError("That category is not yours.")
        return value

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not data.get("map_link") and instance.place_id:
            data["map_link"] = (
                "https://www.google.com/maps/search/?api=1"
                f"&query={quote(instance.restaurant)}&query_place_id={instance.place_id}"
            )
        return data
    

class ProfileSerializer(serializers.Serializer):
    display_name = serializers.CharField(max_length=50)


def make_snippet(text, query, radius=22):
    index = text.lower().find(query.lower()) if query else -1
    if index == -1:
        return ""
    start = max(0, index - radius)
    end = min(len(text), index + len(query) + radius)
    snippet = text[start:end].strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(text):
        snippet = snippet + "…"
    return snippet


class SearchResultSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    note_snippet = serializers.SerializerMethodField()

    class Meta:
        model = Dish
        fields = ["id", "restaurant", "name", "photo", "category", "category_name", "note_snippet"]

    def get_note_snippet(self, obj):
        return make_snippet(obj.note, self.context.get("q", ""))

class ToEatSerializer(serializers.ModelSerializer):

    class Meta:
        model = ToEatItem
        fields = ["id", "restaurant", "name", "note", "place_id", "map_link", "position", "created_at"]
        read_only_fields = ["position", "created_at"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not data.get("map_link") and instance.place_id:
            data["map_link"] = (
                "https://www.google.com/maps/search/?api=1"
                f"&query={quote(instance.restaurant)}&query_place_id={instance.place_id}"
            )
        return data

    def validate_restaurant(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter the restaurant.")
        return value

class ToEatSearchSerializer(ToEatSerializer):
    note_snippet = serializers.SerializerMethodField()

    class Meta(ToEatSerializer.Meta):
        fields = list(ToEatSerializer.Meta.fields) + ["note_snippet"]

    def get_note_snippet(self, obj):
        return make_snippet(obj.note, self.context.get("q", ""))